package org.pokeldn.usbprobe;

import android.hardware.usb.*;
import java.io.IOException;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

/** The board's serial link over Android's USB host API: Espressif's native USB (CDC-ACM), or a classic
 *  ESP32's CP210x or CH340 bridge through its vendor requests [Linux drivers/usb/serial/cp210x.c,
 *  drivers/usb/serial/ch341.c]. */
public final class UsbStream implements AutoCloseable {
    private static final int CP210X_OUT = 0x41;   /* vendor request to the interface */
    private static final int CP210X_IFC_ENABLE = 0x00, CP210X_SET_LINE_CTL = 0x03, CP210X_SET_MHS = 0x07,
        CP210X_SET_BAUDRATE = 0x1e;
    private static final int CH340_OUT = 0x40, CH340_IN = 0xc0;
    private final boolean cp210x, ch34x;
    private final UsbDeviceConnection connection;
    private final UsbInterface control, data;
    private UsbInterface[] claimed;
    private final UsbEndpoint input, output;
    private volatile boolean closed;
    private volatile IOException readFailure;
    private final ArrayBlockingQueue<byte[]> incoming = new ArrayBlockingQueue<>(256);
    private Thread reader;
    private Thread writer;
    private final Object readLock = new Object();
    private final Object closeLock = new Object();
    private volatile UsbRequest readRequest;
    private volatile boolean queuedWrites;
    private volatile IOException writeFailure;
    private final ArrayBlockingQueue<byte[]> outgoing = new ArrayBlockingQueue<>(1024);
    private final Object writeProgress = new Object();
    private long enqueuedBytes, sentBytes;
    private byte[] remainder = new byte[0];

    public UsbStream(UsbManager manager, UsbDevice device) throws IOException {
        cp210x = Setup.isCp210x(device.getVendorId(), device.getProductId());
        ch34x = Setup.isCh340(device.getVendorId(), device.getProductId());
        UsbInterface ctl = null, dat = null;
        if (ch34x) {
            dat = ctl = device.getInterface(device.getInterfaceCount() - 1);   // one interface with bulk data
        } else {
            for (int i = 0; i < device.getInterfaceCount(); i++) {
                UsbInterface iface = device.getInterface(i);
                if (cp210x && i == 0) ctl = dat = iface;    // one vendor interface: requests and bulk data
                if (!cp210x && iface.getInterfaceClass() == 2) ctl = iface;
                if (!cp210x && iface.getInterfaceClass() == 10) dat = iface;
            }
        }
        if (ctl == null || dat == null)
            throw new IOException(cp210x ? "Missing CP210x interface" : ch34x ? "Missing CH340 interface" : "Missing CDC interfaces");
        control = ctl; data = dat;
        UsbEndpoint in = null, out = null;
        for (int i = 0; i < data.getEndpointCount(); i++) {
            UsbEndpoint endpoint = data.getEndpoint(i);
            if (endpoint.getType() != UsbConstants.USB_ENDPOINT_XFER_BULK) continue;
            if (endpoint.getDirection() == UsbConstants.USB_DIR_IN) in = endpoint;
            else out = endpoint;
        }
        if (in == null || out == null) throw new IOException("Missing bulk endpoints");
        input = in; output = out;
        connection = manager.openDevice(device);
        if (connection == null) throw new IOException("USB open failed");
        try {
            if (ch34x) {
                claimed = new UsbInterface[device.getInterfaceCount()];
                for (int i = 0; i < claimed.length; i++) claimed[i] = device.getInterface(i);
            } else {
                claimed = data == control ? new UsbInterface[]{control} : new UsbInterface[]{control, data};
            }
            for (UsbInterface iface : claimed)
                if (!connection.claimInterface(iface, true)) throw new IOException("USB interface claim failed");
            // 8N1 (and the CP210x's UART switched on), then DTR and RTS low: a classic board's
            // auto-reset circuit leaves EN and IO0 high, the chip running.
            if (cp210x) {
                if (connection.controlTransfer(CP210X_OUT, CP210X_IFC_ENABLE, 1, control.getId(), null, 0, 1000) < 0
                        || connection.controlTransfer(CP210X_OUT, CP210X_SET_LINE_CTL, 0x0800, control.getId(), null, 0, 1000) < 0)
                    throw new IOException("CP210x setup failed");
            } else if (ch34x) {
                ch340Setup();
            }
            setBaud(115200);
            setLines(false, false);
        } catch (IOException error) { close(); throw error; }
        reader = new Thread(this::receiveLoop, "android-usb-reader");
        reader.start();
        writer = new Thread(this::writeLoop, "android-usb-writer");
        writer.start();
    }

    private void receiveLoop() {
        UsbRequest request = new UsbRequest();
        readRequest = request;
        try {
            if (!request.initialize(connection, input)) throw new IOException("USB request init failed");
            ByteBuffer buffer = ByteBuffer.allocateDirect(16384);
            while (!closed) {
                buffer.clear();
                synchronized (readLock) {
                    if (closed) break;
                    if (!request.queue(buffer)) throw new IOException("USB request queue failed");
                }
                UsbRequest result = connection.requestWait();
                if (closed) break;
                if (result == null) throw new IOException("USB receive failed");
                int count = buffer.position();
                if (count == 0) continue;
                byte[] bytes = new byte[count];
                buffer.flip(); buffer.get(bytes);
                if (!incoming.offer(bytes)) throw new IOException("Android USB receive queue overflow");
            }
        } catch (Exception error) {
            if (!closed) readFailure = new IOException("USB reader: " + error, error);
        } finally {
            readRequest = null;
            try { request.cancel(); } catch (RuntimeException ignored) { }
            try { request.close(); } catch (RuntimeException ignored) { }
        }
    }

    public synchronized byte[] read(int size) throws IOException {
        if (closed) throw new IOException("USB stream closed");
        if (readFailure != null) throw readFailure;
        try {
            byte[] bytes = remainder.length > 0 ? remainder : incoming.poll(20, TimeUnit.MILLISECONDS);
            if (bytes == null) return new byte[0];
            int count = Math.min(size, bytes.length);
            remainder = Arrays.copyOfRange(bytes, count, bytes.length);
            return Arrays.copyOf(bytes, count);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IOException(error);
        }
    }

    /** Bytes received and not yet read. */
    public synchronized int available() {
        int count = remainder.length;
        for (byte[] chunk : incoming) count += chunk.length;
        return count;
    }

    /** CDC SET_CONTROL_LINE_STATE: bit 0 DTR, bit 1 RTS. The native USB peripheral resets the chip on
     *  the sequence esptool sends (ESP-IDF, USB Serial/JTAG controller). */
    public void setLines(boolean dtr, boolean rts) throws IOException {
        int value = (dtr ? 1 : 0) | (rts ? 2 : 0);
        if (ch34x) {   // CH340 writes inverted DTR and RTS bits
            int lines = ~((dtr ? 0x20 : 0) | (rts ? 0x40 : 0));
            if (connection.controlTransfer(CH340_OUT, 0xa4, lines, 0, null, 0, 1000) < 0)
                throw new IOException("CH340 line state failed");
            return;
        }
        if (cp210x) {   // SET_MHS: the high byte says which lines the low byte writes
            if (connection.controlTransfer(CP210X_OUT, CP210X_SET_MHS, value | 0x300, control.getId(), null, 0, 1000) < 0)
                throw new IOException("CP210x line state failed");
            return;
        }
        if (connection.controlTransfer(0x21, 0x22, value, control.getId(), null, 0, 1000) < 0)
            throw new IOException("CDC line state failed");
    }

    public void setBaud(int baud) throws IOException {
        // S3, C3 and C6 native USB is a byte stream with no line rate. Some Android USB stacks
        // reject CDC SET_LINE_CODING here even though bulk transfers work, so never ask them.
        if (!cp210x && !ch34x) return;
        if (ch34x) { ch340Baud(baud); return; }
        byte[] rate = {(byte)baud, (byte)(baud >> 8), (byte)(baud >> 16), (byte)(baud >> 24)};
        if (connection.controlTransfer(CP210X_OUT, CP210X_SET_BAUDRATE, 0, control.getId(), rate, 4, 1000) != 4)
            throw new IOException("CP210x baud rate failed");
    }

    public boolean isClosed() { return closed || readFailure != null || writeFailure != null; }

    public int write(byte[] bytes) throws IOException {
        if (!queuedWrites) return writeNow(bytes);
        if (closed) throw new IOException("USB stream closed");
        if (writeFailure != null) throw writeFailure;
        synchronized (writeProgress) {
            if (!outgoing.offer(bytes.clone())) throw new IOException("USB write queue overflow");
            enqueuedBytes += bytes.length;
        }
        return bytes.length;
    }

    public void setQueuedWrites(boolean enabled) throws IOException {
        if (!flushWrites(10000)) throw new IOException("USB write flush timeout");
        queuedWrites = enabled;
    }

    public boolean flushWrites(long timeoutMs) throws IOException {
        long deadline = System.nanoTime() + timeoutMs * 1000000;
        synchronized (writeProgress) {
            long target = enqueuedBytes;
            while (sentBytes < target) {
                if (closed) throw new IOException("USB stream closed");
                if (writeFailure != null) throw writeFailure;
                long left = deadline - System.nanoTime();
                if (left <= 0) return false;
                try { TimeUnit.NANOSECONDS.timedWait(writeProgress, left); }
                catch (InterruptedException error) { Thread.currentThread().interrupt(); throw new IOException(error); }
            }
        }
        return true;
    }

    private void writeLoop() {
        try {
            while (!closed) {
                byte[] first = outgoing.take();
                ByteArrayOutputStream batch = new ByteArrayOutputStream(4096);
                batch.write(first, 0, first.length);
                long deadline = System.nanoTime() + 1000000;
                while (batch.size() < 4096) {
                    long left = deadline - System.nanoTime();
                    byte[] next = outgoing.poll(Math.max(0, left), TimeUnit.NANOSECONDS);
                    if (next == null) break;
                    batch.write(next, 0, next.length);
                }
                byte[] bytes = batch.toByteArray();
                writeNow(bytes);
                synchronized (writeProgress) {
                    sentBytes += bytes.length;
                    writeProgress.notifyAll();
                }
            }
        } catch (Exception error) {
            if (!closed) writeFailure = new IOException("USB writer: " + error, error);
            synchronized (writeProgress) { writeProgress.notifyAll(); }
        }
    }

    private int writeNow(byte[] bytes) throws IOException {
        if (closed) throw new IOException("USB stream closed");
        int at = 0;
        while (at < bytes.length) {
            int count = connection.bulkTransfer(output, bytes, at, bytes.length - at, 1000);
            if (count <= 0) throw new IOException("USB write failed at " + at);
            at += count;
        }
        return at;
    }

    /** CH340 open sequence [Linux drivers/usb/serial/ch341.c; usb-serial-for-android Ch34xSerialDriver]. */
    private void ch340Setup() throws IOException {
        byte[] status = ch340In(0x5f, 0);
        if (status[1] != 0) throw new IOException("CH340 setup failed");
        ch340Out(0xa1, 0, 0);
        ch340Baud(9600);
        status = ch340In(0x95, 0x2518);
        if (status[1] != 0) throw new IOException("CH340 setup failed");
        ch340Out(0x9a, 0x2518, 0xc3);   // 8N1, receiver and transmitter on
        ch340In(0x95, 0x0706);
        ch340Out(0xa1, 0x501f, 0xd90a);
        ch340Baud(9600);
        ch340Out(0x9a, 0x2727, 0);   // flow control off
        ch340Out(0xa4, ~0, 0);
        ch340In(0x95, 0x0706);
    }

    private byte[] ch340In(int request, int value) throws IOException {
        byte[] buffer = new byte[2];
        if (connection.controlTransfer(CH340_IN, request, value, 0, buffer, buffer.length, 1000) != buffer.length)
            throw new IOException("CH340 setup failed");
        return buffer;
    }

    private void ch340Out(int request, int value, int index) throws IOException {
        if (connection.controlTransfer(CH340_OUT, request, value, index, null, 0, 1000) < 0)
            throw new IOException("CH340 setup failed");
    }

    private void ch340Baud(int baud) throws IOException {
        int[] words = ch340BaudWords(baud);
        ch340Out(0x9a, 0x1312, words[0]);
        ch340Out(0x9a, 0x0f2c, words[1]);
    }

    /** The two CH340 divisor words, from usb-serial-for-android's Ch34xSerialDriver. */
    static int[] ch340BaudWords(int baud) throws IOException {
        if (baud <= 0) throw new IOException("Invalid CH340 baud rate: " + baud);
        long factor, divisor;
        if (baud == 921600) {
            divisor = 7;
            factor = 0xf300;
        } else if (baud == 307200) {
            divisor = 7;
            factor = 0xd900;
        } else {
            final long base = 1532620800L;
            factor = base / baud;
            divisor = 3;
            while (factor > 0xfff0 && divisor > 0) {
                factor >>= 3;
                divisor--;
            }
            if (factor > 0xfff0) throw new IOException("Unsupported CH340 baud rate: " + baud);
            factor = 0x10000 - factor;
        }
        divisor |= 0x80;
        return new int[]{(int)((factor & 0xff00) | divisor), (int)(factor & 0xff)};
    }

    @Override public void close() {
        synchronized (closeLock) {
            if (closed) return;
            closed = true;
        }
        synchronized (readLock) {
            UsbRequest pending = readRequest;
            if (pending != null) {
                try { pending.cancel(); } catch (RuntimeException ignored) { }
            }
        }
        if (writer != null) writer.interrupt();
        if (reader != null && reader != Thread.currentThread()) {
            try { reader.join(1200); }
            catch (InterruptedException error) { Thread.currentThread().interrupt(); }
        }
        if (writer != null && writer != Thread.currentThread()) {
            try { writer.join(1200); }
            catch (InterruptedException error) { Thread.currentThread().interrupt(); }
        }
        if (cp210x) connection.controlTransfer(CP210X_OUT, CP210X_IFC_ENABLE, 0, control.getId(), null, 0, 100);
        if (claimed != null) for (UsbInterface iface : claimed) connection.releaseInterface(iface);
        connection.close();
        incoming.clear();
        outgoing.clear();
        synchronized (writeProgress) { writeProgress.notifyAll(); }
    }
}
