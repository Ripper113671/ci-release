package org.pokeldn.usbprobe;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.*;
import android.hardware.usb.*;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.util.Log;
import android.view.WindowManager;
import java.io.*;
import java.util.ArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** What the Python side (pokeldn.app.android) asks of Android: the board's USB state and stream,
 *  Settings, saving a file the player picks a place for, keeping the screen on during a run. */
public final class Bridge {
    private static final String PERMISSION = "org.pokeldn.usbprobe.BRIDGE_USB_PERMISSION";
    private static final int SAVE = 11, OPEN = 12, CREATE = 13;
    private static final Object answerLock = new Object();
    private static Intent pendingAnswer;
    private static boolean hasAnswer;
    private static boolean waiting;
    private static final long ANSWER_TIMEOUT_MS = 120000;
    private static Activity activity;
    private static Activity registeredOwner;
    private static UsbManager manager;
    private static volatile boolean denied;
    private static volatile int changes;
    private static boolean serviceStarted;
    private static File saving;
    private static File pendingInstall;

    private static final BroadcastReceiver events = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (PERMISSION.equals(intent.getAction()))
                denied = !intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false);
            changes++;
        }
    };

    static void attach(Activity owner) {
        if (registeredOwner != null) {
            try { registeredOwner.unregisterReceiver(events); } catch (RuntimeException ignored) { }
        }
        activity = owner;
        manager = (UsbManager)owner.getSystemService(Context.USB_SERVICE);
        IntentFilter filter = new IntentFilter(PERMISSION);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
        if (Build.VERSION.SDK_INT >= 33) owner.registerReceiver(events, filter, Context.RECEIVER_NOT_EXPORTED);
        else owner.registerReceiver(events, filter);
        registeredOwner = owner;
    }

    static void detach(Activity owner) {
        if (registeredOwner == owner) {
            try { owner.unregisterReceiver(events); } catch (RuntimeException ignored) { }
            registeredOwner = null;
        }
        if (activity == owner) {
            cancelPendingAnswer();
            activity = null;
            manager = null;
            pendingInstall = null;
        }
    }

    static void refresh() {
        changes++;
        resumeInstall();
    }

    /** Bumped by every plug, unplug, USB prompt answer and return to the app: the Python side re-reads on a change. */
    public static int changes() { return changes; }

    private static UsbDevice board() {
        if (manager == null) return null;
        for (UsbDevice device : manager.getDeviceList().values())
            if (Setup.isBoard(device.getVendorId(), device.getProductId())) return device;
        return null;
    }

    private static boolean bridgeChip() {
        if (manager == null) return false;
        for (UsbDevice device : manager.getDeviceList().values())
            if (Setup.isBridge(device.getVendorId())) return true;
        return false;
    }

    /** "missing", "bridge", "permission", "denied" or "ready", by docs/gui.md's table up to the handshake. */
    public static String usbState() {
        UsbDevice device = board();
        if (device == null) return bridgeChip() ? "bridge" : "missing";
        if (manager.hasPermission(device)) { denied = false; return "ready"; }
        return denied ? "denied" : "permission";
    }

    public static String guidance(String state) {
        Setup.State s = "bridge".equals(state) ? Setup.State.UNSUPPORTED_BRIDGE :
            "permission".equals(state) ? Setup.State.NEEDS_PERMISSION :
            "denied".equals(state) ? Setup.State.PERMISSION_DENIED : Setup.State.NO_DEVICE;
        return Setup.guidance(s, Build.MANUFACTURER, null);
    }

    public static String deviceName() {
        UsbDevice device = board();
        if (device == null) return "";
        String product = device.getProductName();
        if (product != null) return product;
        if (Setup.isCp210x(device.getVendorId(), device.getProductId())) return "ESP32 (CP210x)";
        if (Setup.isCh340(device.getVendorId(), device.getProductId())) return "ESP32 (CH340)";
        return "ESP32 (native USB)";
    }

    public static int deviceVendorId() { UsbDevice device = board(); return device == null ? 0 : device.getVendorId(); }
    public static int deviceProductId() { UsbDevice device = board(); return device == null ? 0 : device.getProductId(); }

    public static void askPermission() {
        UsbDevice device = board();
        Activity owner = activity;
        UsbManager usb = manager;
        if (device == null || owner == null || usb == null) return;
        owner.runOnUiThread(() -> usb.requestPermission(device, PendingIntent.getBroadcast(owner, 0,
            new Intent(PERMISSION).setPackage(owner.getPackageName()), PendingIntent.FLAG_MUTABLE)));
    }

    public static UsbStream open() throws IOException {
        UsbDevice device = board();
        UsbManager usb = manager;
        if (device == null) throw new IOException("No board is plugged in.");
        if (usb == null || !usb.hasPermission(device)) throw new IOException("USB access to the board is not allowed.");
        return new UsbStream(usb, device);
    }

    public static void openSettings() {
        Activity owner = activity;
        if (owner != null) owner.startActivity(new Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    /** Hands a verified APK to Android's package installer. If this app is not yet allowed to install
     *  unknown apps, opens that one switch first and resumes the installer when the player returns. */
    public static boolean installApk(String path) {
        final Activity owner = activity;
        if (owner == null) return false;
        final File file;
        try {
            File root = owner.getFilesDir().getCanonicalFile();
            file = new File(path).getCanonicalFile();
            if (!file.getPath().startsWith(root.getPath() + File.separator) || !file.isFile()) return false;
        } catch (IOException error) {
            Log.e("PokeLDN", "Update file unavailable", error);
            return false;
        }
        final boolean[] opened = {false};
        final CountDownLatch done = new CountDownLatch(1);
        owner.runOnUiThread(() -> {
            try {
                if (!canInstall(owner)) {
                    pendingInstall = file;
                    owner.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + owner.getPackageName())).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                } else {
                    pendingInstall = null;
                    launchInstaller(owner, file);
                }
                opened[0] = true;
            } catch (RuntimeException error) {
                Log.e("PokeLDN", "Could not open the Android installer", error);
            } finally {
                done.countDown();
            }
        });
        try {
            if (!done.await(3, TimeUnit.SECONDS)) return false;
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            return false;
        }
        return opened[0];
    }

    private static boolean canInstall(Activity owner) {
        return Build.VERSION.SDK_INT < 26 || owner.getPackageManager().canRequestPackageInstalls();
    }

    private static void launchInstaller(Activity owner, File file) {
        Intent intent = new Intent(Intent.ACTION_VIEW)
            .setDataAndType(Files.uri(owner, file), "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        owner.startActivity(intent);
    }

    private static void resumeInstall() {
        Activity owner = activity;
        File file = pendingInstall;
        if (owner == null || file == null || !canInstall(owner)) return;
        pendingInstall = null;
        owner.runOnUiThread(() -> {
            try {
                launchInstaller(owner, file);
            } catch (RuntimeException error) {
                Log.e("PokeLDN", "Could not resume the Android installer", error);
            }
        });
    }

    public static void keepAwake(boolean on) {
        Activity owner = activity;
        if (owner == null) return;
        owner.runOnUiThread(() -> {
            if (on) owner.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            else owner.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        });
        // Android 14 grants a connected-device foreground service only with USB access to a device, and
        // crashes an app whose foreground start is refused: no board, no service (an online-only run).
        boolean service = on && "ready".equals(usbState());
        if (service == serviceStarted) return;
        Intent intent = new Intent(owner, RunService.class);
        if (!service) {
            intent.setAction(RunService.STOP);
            serviceStarted = false;
            try {
                // Delivering STOP to an already-running foreground service is allowed here; starting a
                // second foreground service from the background is not. Fall back to a direct stop if
                // Android refuses even this command while the activity is in the background.
                owner.startService(intent);
            } catch (RuntimeException error) {
                Log.e("PokeLDN", "Stopping foreground service", error);
                try {
                    owner.stopService(intent);
                } catch (RuntimeException stopError) {
                    Log.e("PokeLDN", "Direct foreground service stop", stopError);
                }
            }
            return;
        }
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                owner.startForegroundService(intent);
                serviceStarted = true;
            }
            else owner.startService(intent);
            if (Build.VERSION.SDK_INT < 26) serviceStarted = true;
        } catch (RuntimeException error) {
            serviceStarted = false;
            Log.e("PokeLDN", "Foreground service", error);
        }
    }

    /** Asks where to put a copy of `path`; Android's picker names it `name`. */
    public static void saveAs(String path, String name, String type) {
        Activity owner = activity;
        if (owner == null) return;
        saving = new File(path);
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(type == null || type.isEmpty() ? "application/octet-stream" : type).putExtra(Intent.EXTRA_TITLE, name);
        owner.runOnUiThread(() -> owner.startActivityForResult(intent, SAVE));
    }

    /** Hands `path` to another app (Files, a messenger) through Android's share sheet. */
    public static void share(String path, String type) {
        Activity owner = activity;
        if (owner == null) return;
        Uri uri = Files.uri(owner, new File(path));
        Intent intent = new Intent(Intent.ACTION_SEND).setType(type == null || type.isEmpty() ? "application/octet-stream" : type)
            .putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        owner.runOnUiThread(() -> owner.startActivity(Intent.createChooser(intent, null)));
    }

    /** Copies text with Android's own clipboard; the WebView refuses navigator.clipboard in this app. */
    public static boolean copyText(String value) {
        final Activity owner = activity;
        if (owner == null) return false;
        final boolean[] copied = {false};
        final CountDownLatch done = new CountDownLatch(1);
        owner.runOnUiThread(() -> {
            try {
                ClipboardManager clipboard = (ClipboardManager)owner.getSystemService(Context.CLIPBOARD_SERVICE);
                if (clipboard != null) {
                    clipboard.setPrimaryClip(ClipData.newPlainText("pokeforge", value == null ? "" : value));
                    copied[0] = true;
                }
            } catch (RuntimeException error) {
                Log.e("PokeLDN", "Clipboard failed", error);
            } finally {
                done.countDown();
            }
        });
        try {
            if (!done.await(2, TimeUnit.SECONDS)) return false;
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            return false;
        }
        return copied[0];
    }

    /** Blocks the calling (Python) thread on Android's file picker; each chosen document is copied
     *  into the app's own files (a chosen prod.keys must outlast a cache clear), since a web page's
     *  picker gives no paths. Returns their paths. */
    public static String[] pickFiles(boolean multiple) throws InterruptedException {
        Activity owner = activity;
        if (owner == null) return new String[0];
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, multiple);
        beginAnswer();
        try { owner.runOnUiThread(() -> owner.startActivityForResult(intent, OPEN)); }
        catch (RuntimeException error) { clearAnswer(); throw error; }
        Object answer = awaitAnswer();
        if (!(answer instanceof Intent)) return new String[0];
        Intent data = (Intent)answer;
        ArrayList<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null)
            for (int i = 0; i < data.getClipData().getItemCount(); i++) uris.add(data.getClipData().getItemAt(i).getUri());
        else if (data.getData() != null) uris.add(data.getData());
        File folder = new File(owner.getFilesDir(), "picked/" + System.nanoTime());
        folder.mkdirs();
        ArrayList<String> paths = new ArrayList<>();
        for (Uri uri : uris) {
            File target = new File(folder, displayName(owner, uri));
            try (InputStream in = owner.getContentResolver().openInputStream(uri); OutputStream out = new FileOutputStream(target)) {
                copy(in, out);
                paths.add(target.getAbsolutePath());
            } catch (IOException error) { Log.e("PokeLDN", "Pick failed", error); }
        }
        return paths.toArray(new String[0]);
    }

    /** Blocks on Android's "save as" picker; returns the chosen document's address, or "" if cancelled. */
    public static String createDocument(String name) throws InterruptedException {
        Activity owner = activity;
        if (owner == null) return "";
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE, name);
        beginAnswer();
        try { owner.runOnUiThread(() -> owner.startActivityForResult(intent, CREATE)); }
        catch (RuntimeException error) { clearAnswer(); throw error; }
        Object answer = awaitAnswer();
        return answer instanceof Intent && ((Intent)answer).getData() != null ? ((Intent)answer).getData().toString() : "";
    }

    private static void beginAnswer() {
        synchronized (answerLock) {
            pendingAnswer = null;
            hasAnswer = false;
            waiting = true;
        }
    }

    private static void clearAnswer() {
        synchronized (answerLock) {
            pendingAnswer = null;
            hasAnswer = false;
            waiting = false;
        }
    }

    private static Object awaitAnswer() throws InterruptedException {
        long deadline = System.currentTimeMillis() + ANSWER_TIMEOUT_MS;
        synchronized (answerLock) {
            try {
                while (!hasAnswer) {
                    long left = deadline - System.currentTimeMillis();
                    if (left <= 0 || !waiting) return Boolean.FALSE;
                    answerLock.wait(left);
                }
                Intent answer = pendingAnswer;
                pendingAnswer = null;
                return answer == null ? Boolean.FALSE : answer;
            } finally {
                waiting = false;
                hasAnswer = false;
                pendingAnswer = null;
            }
        }
    }

    private static void cancelPendingAnswer() {
        synchronized (answerLock) {
            if (!waiting) return;
            pendingAnswer = null;
            hasAnswer = true;
            answerLock.notifyAll();
        }
    }

    public static void copyToDocument(String path, String uri) throws IOException {
        Activity owner = activity;
        if (owner == null) throw new IOException("The app is not open.");
        try (InputStream in = new FileInputStream(path);
             OutputStream out = owner.getContentResolver().openOutputStream(Uri.parse(uri), "wt")) {
            copy(in, out);
        }
    }

    private static String displayName(Activity owner, Uri uri) {
        String name = null;
        try (android.database.Cursor cursor = owner.getContentResolver().query(uri,
                new String[] {android.provider.OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) name = cursor.getString(0);
        } catch (Exception ignored) { }
        if (name == null || name.isEmpty()) name = uri.getLastPathSegment();
        return name == null ? "file" : name.replace('/', '_');
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[65536];
        int count;
        while ((count = in.read(buffer)) > 0) out.write(buffer, 0, count);
    }

    static boolean onResult(int request, int result, Intent data) {
        if (request == OPEN || request == CREATE) {
            synchronized (answerLock) {
                if (!waiting) return true;
                pendingAnswer = result == Activity.RESULT_OK && data != null ? data : null;
                hasAnswer = true;
                answerLock.notifyAll();
            }
            return true;
        }
        return finishSave(request, result, data);
    }

    static boolean finishSave(int request, int result, Intent data) {
        if (request != SAVE) return false;
        File source = saving;
        saving = null;
        if (result != Activity.RESULT_OK || data == null || data.getData() == null || source == null) return true;
        Activity owner = activity;
        if (owner == null) return true;
        new Thread(() -> {
            try (InputStream in = new FileInputStream(source);
                 OutputStream out = owner.getContentResolver().openOutputStream(data.getData())) {
                byte[] buffer = new byte[65536];
                int count;
                while ((count = in.read(buffer)) > 0) out.write(buffer, 0, count);
            } catch (IOException error) { Log.e("PokeLDN", "Save failed", error); }
        }, "save").start();
        return true;
    }

    private Bridge() {}
}
