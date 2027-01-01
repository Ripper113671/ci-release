using System.Diagnostics.CodeAnalysis;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Text.Json.Nodes;
using PKHeX.Core;
using static PKHeX.Core.GameVersion;


// A class rather than top-level statements keeps Main and Serve available to the build and tests.
static partial class Program
{
    static void Main() => Serve();

    // A language pack's BCP 47 tag -> PKHeX's text language; a TW, HK or MO region is Traditional Chinese.
    static string DisplayLanguage(string? tag)
    {
        var parts = (tag ?? "en").ToLowerInvariant().Split('-');
        return parts[0] switch
        {
            "zh" => parts.Skip(1).Any(p => p is "hant" or "tw" or "hk" or "mo") ? "zh-Hant" : "zh-Hans",
            "ja" or "fr" or "it" or "de" or "es" or "ko" => parts[0],
            _ => "en",
        };
    }

    internal static void Serve()
    {
        var english = GameInfo.GetStrings("en");
        var strings = english;
        var displayLanguage = "en";
        // Cut, Fly, Surf, Strength, Waterfall, Flash, Rock Smash, Dive
        var hiddenMoves = new HashSet<ushort> { 15, 19, 57, 70, 127, 148, 249, 291 };
        // Diamond to SoulSilver: Cut, Fly, Surf, Strength, Waterfall, Rock Smash, Whirlpool, Rock Climb, Defog
        var hiddenMoves4 = new HashSet<ushort> { 15, 19, 57, 70, 127, 249, 250, 431, 432 };
        var games = new Dictionary<string, Game>
        {
            ["frlg"] = new([FR, LG, E, R, S], PersonalTable.FR, EntityContext.Gen3, () => new PK3(), DecryptedParty),
            // Ruby, Sapphire and Emerald, ahead of a Switch release (docs/rse.md).
            ["rse"] = new([E, R, S, FR, LG], PersonalTable.E, EntityContext.Gen3, () => new PK3(), DecryptedParty),
            ["lgpe"] = new([GP, GE], PersonalTable.GG, EntityContext.Gen7b, () => new PB7(), EncryptedParty),
            ["bdsp"] = new([BD, SP], PersonalTable.BDSP, EntityContext.Gen8b, () => new PB8(), EncryptedStored),
            ["swsh"] = new([SW, SH], PersonalTable.SWSH, EntityContext.Gen8, () => new PK8(), EncryptedParty),
            ["pla"] = new([PLA], PersonalTable.LA, EntityContext.Gen8a, () => new PA8(), EncryptedParty),
            ["sv"] = new([SL, VL], PersonalTable.SV, EntityContext.Gen9, () => new PK9(), EncryptedParty),
            // The app frames the decrypted record into Z-A's offer message (pokeldn.za.pokemon.build_offer).
            ["za"] = new([ZA], PersonalTable.ZA, EntityContext.Gen9a, () => new PA9(), DecryptedParty),
        };

        // The app's HOME tracker setting (docs/gui.md, The bank): "empty" leaves a tracker HOME would have issued unset
        // and accepts PKHeX's one complaint about it; "made" fills it. HOME 3.1.0 refuses a tracker it did not issue.
        var emptyTracker = true;
        var allowIllegal = false;   // the app's Allow non-legal Pokemon setting
        var madeTrackers = new HashSet<ulong>();

        while (Console.ReadLine() is { } line)
        {
            JsonObject reply;
            var previousStrings = GameInfo.Strings;
            try
            {
                var request = JsonNode.Parse(line)!.AsObject();
                // A reply's names; the record's own language and the Showdown parser stay as requested.
                displayLanguage = DisplayLanguage((string?)request["display_language"]);
                strings = GameInfo.GetStrings(displayLanguage);
                // Location lists are read from GameInfo's shared data source, not from `strings` directly.
                GameInfo.Strings = strings;
                emptyTracker = (string?)request["home_tracker"] != "made";
                // The bank import also keeps one under Import non-legal Pokemon into the bank (bank_illegal).
                allowIllegal = (bool?)request["allow_illegal"] == true || (bool?)request["bank_illegal"] == true;
                madeTrackers.Clear();
                var game = games[(string)request["game"]!];
                reply = (string)request["cmd"]! switch
                {
                    "species" => Species(game),
                    "names" => Names(game, (string)request["list"]!),
                    "options" => Options(game, request),
                    "encounters" => EncounterList(game, request),
                    "locations" => Locations(game, request),
                    "gender_ratio" => GenderRatio(game, request),
                    "make" => Make(game, request),
                    "remake" => Remake(game, request),
                    "match_mark" => MatchMark(game, request),
                    "paste" => Paste(game, request),
                    "check" => Check(game, Convert.FromBase64String((string)request["data"]!), request),
                    "marks" => MarkList(game, Convert.FromBase64String((string)request["data"]!)),
                    "ribbons" => RibbonList(game, Convert.FromBase64String((string)request["data"]!)),
                    "owner" => Owner(game, Convert.FromBase64String((string)request["data"]!)),
                    "gift" => Gift(Convert.FromBase64String((string)request["data"]!)),
                    "events" => Events(),
                    "event" => Event(game, request),
                    "gift_events" => GiftEventList(game, request),
                    "gift_event" => GiftEvent(game, request),
                    "sav_read" => SaveRead(game, request),
                    "sav_box" => SaveBox(game, request),
                    "sav_edit" => SaveEdit(game, request),
                    "import" => Import(request),
                    "move" => Move(game, request),
                    "destinations" => Destinations(game, request),
                    "raid_scan" => RaidScan.Run(request),
                    "raid_boss" => RaidBoss(game, request),
                    "wild_areas" => Wild.AreasReply(strings),
                    "wild_legal" => Wild.LegalReply(request, strings, Plain),
                    "wild_species" => Wild.SpeciesReply(request, strings),
                    var other => throw new ArgumentException($"unknown command {other}"),
                };
                reply["ok"] = true;
            }
            catch (Exception e)
            {
                reply = new JsonObject { ["ok"] = false, ["error"] = e.Message };
            }
            finally
            {
                GameInfo.Strings = previousStrings;
            }
            Console.WriteLine(reply.ToJsonString());
        }

        JsonObject Species(Game game)
        {
            var list = new JsonArray();
            for (ushort s = 1; s <= game.Table.MaxSpeciesID; s++)
            {
                var name = strings.specieslist[s];
                if (FirstForm(game, s) is not null)
                    list.Add((JsonNode?)new JsonObject { ["id"] = s, ["name"] = name });
            }
            return new JsonObject { ["species"] = list };
        }

        // Legends Arceus holds 16 species only in their Hisuian form (Growlithe, Zorua, Decidueye...): form 0 is absent.
        byte? FirstForm(Game game, ushort species)
        {
            for (byte f = 0; f < game.FormCount(species); f++)
                if (game.Present(species, f))
                    return f;
            return null;
        }

        // PKHeX's Unown roll ignores Shiny, and its data gives Viapois Chamber's 1% slot as Z where the game gives !
        // [pokefirered wild_encounter.c:62]; its legality check accepts that !. Rolled here as GenerateWildMon does.
        static void Tanoby(PK3 pk, EncounterSlot3 slot, byte letter, bool shiny, EncounterCriteria criteria)
        {
            const byte Exclamation = 26, Viapois = 194;
            if (letter == Exclamation && slot.Form == 25 && slot.Location == Viapois)
            {
                var (min, max) = SlotMethodH.GetRangeGrass(11);
                while (true)
                {
                    var seed = Util.Rand32();
                    var esv = LCRNG.Next16(ref seed) % 100;
                    if (esv < min || esv > max)
                        continue;
                    seed = LCRNG.Next(seed);
                    uint pid;
                    do
                        pid = LCRNG.Next16(ref seed) << 16 | LCRNG.Next16(ref seed);
                    while (EntityPID.GetUnownForm3(pid) != Exclamation);
                    var iv32 = ClassicEraRNG.GetSequentialIVs(ref seed);
                    if (shiny && !ShinyUtil.GetIsShiny3(pk.ID32, pid))
                        continue;
                    if (criteria.IsSpecifiedIVs(2) && !criteria.IsSatisfiedIVs(iv32))
                        continue;
                    pk.PID = pid;
                    pk.IV32 = iv32;
                    pk.RefreshAbility((int)(pid & 1));
                    return;
                }
            }
            if (letter != slot.Form)
                return;
            for (var n = 0; shiny && !pk.IsShiny && n < 1 << 20; n++)
                slot.SetRandomUnown(pk, criteria, Util.Rand32());
        }

        // Gen 3 cartridges differ on Deoxys's base stats (FR Attack, LG Defense, E Speed, RS Normal).
        static IPersonalTable PersonalFor(Game game, GameVersion version) => version switch
        {
            FR => PersonalTable.FR,
            LG => PersonalTable.LG,
            E => PersonalTable.E,
            R or S => PersonalTable.RS,
            _ => game.Table,
        };

        // The encounters a build tries: per version wild slots, static encounters, trades, eggs; Mystery Gifts last, as an
        // event's fixed PID makes a new-PID offer illegal. PKHeX lists eggs first; each kind is cut at 80 on its own
        // (docs/architecture.md, Encounter order).
        List<IEncounterable> Encounters(PKM blank, ITrainerInfo trainer, ReadOnlyMemory<ushort> moves,
                                         GameVersion[] versions, int perGroup = 80,
                                         Func<IEncounterable, bool>? keep = null)
        {
            List<IEncounterable> found = [], gifts = [];
            // Let's Go's GO Park holds Pokemon brought from GO, with GO as their origin.
            if (blank is PB7)
                versions = [.. versions, GameVersion.GO];
            try
            {
                foreach (var version in versions)
                    foreach (var group in (EncounterTypeGroup[])[EncounterTypeGroup.Slot, EncounterTypeGroup.Static,
                                 EncounterTypeGroup.Trade, EncounterTypeGroup.Egg, EncounterTypeGroup.Mystery])
                    {
                        EncounterMovesetGenerator.PriorityList = [group];
                        IEnumerable<IEncounterable> generated = EncounterMovesetGenerator.GenerateEncounters(
                            blank, trainer, moves, version);
                        if (keep is not null)
                            generated = generated.Where(keep);
                        (group == EncounterTypeGroup.Mystery ? gifts : found)
                            .AddRange(generated.Take(perGroup));
                    }
            }
            finally
            {
                EncounterMovesetGenerator.ResetFilters();
            }
            return [.. found, .. gifts];
        }

        static bool IsAlpha(IEncounterable encounter) => encounter is IAlphaReadOnly { IsAlpha: true };

        // A choice of encounter is a group: one kind of encounter at one place in one version, every slot and level
        // of it, or one Mystery Gift card.
        static string EncounterKey(IEncounterable e) => e switch
        {
            MysteryGift gift => $"gift|{gift.Generation}|{gift.CardID}|{gift.Species}|{gift.Form}",
            // GO lists one slot per event window; a choice is the kind (wild, raid, research) over every window.
            IPogoSlot go => $"go|{e.Version}|{e.Species}|{e.Form}|{go.Type}",
            _ => $"{e.GetType().Name}|{e.Version}|{e.Species}|{e.Form}|{e.Location}|{e.LongName}",
        };

        string EncounterPlace(IEncounterable e)
        {
            if (e is MysteryGift gift)
                return gift.CardTitle is { Length: > 0 } title ? title : $"#{gift.CardID:0000}";
            if (e is not ILocation place)
                return "";
            var location = place.GetLocation();
            return location == 0 ? "" : strings.GetLocationName(location != place.Location, location,
                e.Generation, e.Generation, e.Version);
        }

        // The encounters a build of the species and form can come from, grouped (EncounterKey), in the build's order.
        JsonObject EncounterList(Game game, JsonObject request)
        {
            var species = checked((ushort)(int)request["species"]!);
            var first = FirstForm(game, species) ?? throw new ArgumentException("This species is absent from the selected game.");
            var form = checked((byte)((int?)request["form"] ?? first));
            if (!game.Present(species, form))
                form = first;
            var (versions, trainer) = Trainer(game, request);
            var blank = game.Blank();
            blank.Species = species;
            blank.Form = form;
            var groups = new Dictionary<string, (IEncounterable Encounter, int Low, int High, bool Shiny)>();
            var order = new List<string>();
            foreach (var encounter in Encounters(blank, trainer, ReadOnlyMemory<ushort>.Empty, versions))
            {
                if (encounter is not IEncounterConvertible)
                    continue;
                var key = EncounterKey(encounter);
                var shiny = encounter.Shiny != Shiny.Never;
                if (groups.TryGetValue(key, out var seen))
                    groups[key] = (seen.Encounter, Math.Min(seen.Low, encounter.LevelMin), Math.Max(seen.High, encounter.LevelMax), seen.Shiny || shiny);
                else
                {
                    groups[key] = (encounter, encounter.LevelMin, encounter.LevelMax, shiny);
                    order.Add(key);
                }
            }
            var list = new JsonArray();
            foreach (var key in order)
            {
                var (encounter, low, high, shiny) = groups[key];
                list.Add((JsonNode?)new JsonObject
                {
                    ["key"] = key,
                    ["kind"] = encounter is IPogoSlot go ? $"GO Encounter ({go.Type})" : encounter.LongName,
                    ["place"] = EncounterPlace(encounter),
                    ["version"] = encounter.Version.ToString(),
                    ["species"] = encounter.Species == species ? "" : strings.specieslist[encounter.Species],
                    ["egg"] = encounter.IsEgg,
                    ["gift"] = encounter is MysteryGift,
                    ["level_min"] = low,
                    ["level_max"] = high,
                    ["shiny"] = shiny,
                });
            }
            return new JsonObject { ["encounters"] = list };
        }

        JsonObject GenderRatio(Game game, JsonObject request)
        {
            var species = checked((ushort)(int)request["species"]!);
            var form = checked((byte)((int?)request["form"] ?? 0));
            if (!game.Present(species, form))
                form = FirstForm(game, species) ?? 0;
            return new JsonObject { ["ratio"] = (int)game.Table.GetFormEntry(species, form).Gender };
        }

        JsonObject Names(Game game, string list)
        {
            if (list == "species")
                return new JsonObject { ["names"] = Species(game)["species"]!.DeepClone() };
            if (list == "species3")
            {
                var species = new JsonArray();
                for (ushort id = 1; id <= 386; id++)
                    species.Add((JsonNode?)new JsonObject { ["id"] = SpeciesConverter.GetInternal3(id), ["name"] = strings.specieslist[id] });
                return new JsonObject { ["names"] = species };
            }
            var blank = game.Blank();
            var names = new JsonArray();
            void Add(int id, string name, int? pp = null, bool ppUp = false)
            {
                if (!string.IsNullOrWhiteSpace(name))
                {
                    var item = new JsonObject { ["id"] = id, ["name"] = name };
                    if (pp is { } value)
                    {
                        item["pp"] = value;
                        item["pp_up"] = ppUp;
                    }
                    names.Add((JsonNode?)item);
                }
            }
            switch (list)
            {
                case "moves":
                    var dummied = MoveInfo.GetDummiedMovesHashSet(game.Context);
                    for (ushort m = 1; m <= blank.MaxMoveID; m++)
                        if (!MoveInfo.IsDummiedMove(dummied, m))
                            Add(m, strings.movelist[m], MoveInfo.GetPP(game.Context, m), Legal.IsPPUpAvailable(m));
                    break;
                case "items":
                    // Gen 3 keeps its own item ids (Rare Candy 68, national 50); "???" marks the unused ones.
                    // FireRed's table ends at 374 [pokefirered include/constants/items.h]; 375-376 are Emerald's.
                    var names3 = strings.GetItemStrings(game.Context, game.Versions[0]);
                    var last = game.Context == EntityContext.Gen3 ? 374 : blank.MaxItemID;
                    for (var i = 1; i <= last && i < names3.Length; i++)
                        if (names3[i] != "???")
                            Add(i, names3[i]);
                    break;
                case "bag" when game.Context == EntityContext.Gen8:
                    foreach (var i in GiftItems().Order())
                        Add(i, strings.itemlist[i]);
                    break;
                case "bag" when game.Context == EntityContext.Gen9:
                    // What a Tera Raid reward may give: every pouch but the key items, unreleased items left out.
                    foreach (var i in RaidRewardItems().Order())
                        Add(i, strings.itemlist[i]);
                    break;
                case "held":
                    var items = strings.GetItemStrings(game.Context, game.Versions[0]);
                    for (var i = 1; i < items.Length; i++)
                        if (ItemRestrictions.IsHeldItemAllowed(i, game.Context))
                            Add(i, items[i]);
                    break;
                case "balls":
                    for (var b = 1; b <= blank.MaxBallID; b++)
                        Add(b, strings.balllist[b]);
                    break;
                case "abilities":
                    for (var a = 1; a <= blank.MaxAbilityID; a++)
                        Add(a, strings.abilitylist[a]);
                    break;
                case "ribbons" when game.Context == EntityContext.Gen8:
                    // The ribbons a WC8 card's list may carry, by RibbonIndex; the marks after them are a wild roll.
                    for (var r = 0; r < (int)RibbonIndex.MarkLunchtime; r++)
                        if (strings.Ribbons.GetNameSafe($"Ribbon{(RibbonIndex)r}", out var ribbon))
                            Add(r, ribbon);
                    break;
                default:
                    throw new ArgumentException($"unknown list {list}");
            }
            return new JsonObject { ["names"] = names };
        }

        // The location choices PKHeX exposes for one origin version; the editor asks again when its game changes.
        JsonObject Locations(Game game, JsonObject request)
        {
            var version = (GameVersion)(int)request["version"]!;
            return new JsonObject
            {
                ["met"] = LocationList(version, game.Context, false),
                ["egg"] = LocationList(version, game.Context, true),
            };
        }

        static JsonArray LocationList(GameVersion version, EntityContext context, bool egg)
        {
            var list = new JsonArray();
            foreach (var item in GameInfo.GetLocationList(version, context, egg))
                list.Add((JsonNode?)new JsonObject { ["id"] = item.Value, ["name"] = item.Text });
            return list;
        }

        // What the offer options can ask of this species in this game; the GUI shows only what is listed.
        JsonObject Options(Game game, JsonObject request)
        {
            var species = checked((ushort)(int)request["species"]!);
            var first = FirstForm(game, species);
            if (first is null)
                throw new ArgumentException("This species is absent from the selected game.");
            var form = checked((byte)((int?)request["form"] ?? first ?? (byte)0));
            if (!game.Present(species, form))
                form = first ?? (byte)0;
            var (versions, trainer) = Trainer(game, request);
            var detail = PersonalFor(game, versions[0]).GetFormEntry(species, form);
            // A ball is listed when PKHeX permits it for at least one encounter of the species.
            var blank = game.Blank();
            blank.Species = species;
            blank.Form = form;
            var permitted = new HashSet<Ball>();
            Span<Ball> found = stackalloc Ball[BallApplicator.MaxBallSpanAlloc];
            foreach (var encounter in Encounters(blank, trainer, ReadOnlyMemory<ushort>.Empty, versions))
            {
                if (encounter is not IEncounterConvertible convertible)
                    continue;
                var pk = convertible.ConvertToPKM(trainer);
                foreach (var ball in found[..BallApplicator.GetLegalBalls(found, pk, encounter)])
                    permitted.Add(ball);
            }
            var balls = new JsonArray();
            foreach (var ball in permitted.Order())
                balls.Add((JsonNode?)new JsonObject { ["id"] = (int)ball, ["name"] = strings.balllist[(int)ball] });
            // An ability is listed when a legal Pokemon of the species can carry it (Let's Go has no hidden ability to give).
            var abilities = new JsonArray();
            // Legends Z-A has no abilities in battle.
            if (game.Context != EntityContext.Gen9a)
                foreach (var id in Enumerable.Range(0, detail.AbilityCount).Select(detail.GetAbilityAtIndex).Distinct())
                {
                    var probe = request.DeepClone().AsObject();
                    if (probe["options"] is not JsonObject probeOptions)
                        probe["options"] = probeOptions = new JsonObject();
                    probeOptions["ability"] = id;
                    probeOptions["form"] = (int)form;
                    try
                    {
                        Make(game, probe);
                    }
                    catch (InvalidOperationException)
                    {
                        continue;
                    }
                    abilities.Add((JsonNode?)new JsonObject { ["id"] = id, ["name"] = strings.abilitylist[id] });
                }
            var natures = new JsonArray();
            for (var n = 0; n < 25; n++)
                natures.Add((JsonNode?)new JsonObject { ["id"] = n, ["name"] = strings.natures[n] });
            var effort = game.Blank() switch
            {
                IAwakened => new JsonObject { ["kind"] = "avs", ["max"] = AwakeningUtil.AwakeningMax },
                IGanbaru => new JsonObject { ["kind"] = "gvs", ["max"] = GanbaruExtensions.TrueMax },
                _ => new JsonObject { ["kind"] = "evs", ["max"] = EffortValues.Max252, ["total"] = EffortValues.Max510 },
            };
            var forms = new JsonArray();
            var formNames = FormConverter.GetFormList(species, strings.types, strings.forms, game.Context);
            for (byte f = 0; f < game.FormCount(species); f++)
                if (game.Present(species, f))
                    forms.Add((JsonNode?)new JsonObject { ["id"] = f, ["name"] = f < formNames.Length && formNames[f].Length > 0 ? formNames[f] : $"Form {f}" });
            var teras = new JsonArray();
            if (game.Context == EntityContext.Gen9 && TeraTypeUtil.CanChangeTeraType(species))
            {
                for (var type = 0; type <= TeraTypeUtil.MaxType; type++)
                    teras.Add((JsonNode?)new JsonObject { ["id"] = type, ["name"] = strings.types[type] });
                teras.Add((JsonNode?)new JsonObject { ["id"] = TeraTypeUtil.Stellar,
                                          ["name"] = strings.types[TeraTypeUtil.StellarTypeDisplayStringIndex] });
            }
            var versionsJson = new JsonArray();
            foreach (var version in versions)
                versionsJson.Add((JsonNode?)new JsonObject { ["id"] = (int)version, ["name"] = GameInfo.GetVersionName(version) });
            var typesJson = new JsonArray(Enumerable.Range(0, 18).Select(type =>
                (JsonNode?)new JsonObject { ["id"] = type, ["name"] = strings.types[type] }).ToArray());
            var draft = new JsonObject
            {
                ["draft"] = true,
                ["version"] = (int)versions[0],
                ["versions"] = versionsJson,
                ["met_location"] = 0,
                ["met_locations"] = LocationList(versions[0], game.Context, false),
                ["met_level"] = 0,
                ["met_date"] = "",
                ["egg_location"] = 0,
                ["egg_locations"] = LocationList(versions[0], game.Context, true),
                ["egg_date"] = "",
                ["is_egg"] = false,
                ["fateful"] = false,
                ["battle_version"] = blank is IBattleVersion ? 0 : (int?)null,
                ["obedience"] = blank is IObedienceLevel ? 0 : (byte?)null,
                ["stats"] = new JsonArray(0, 0, 0, 0, 0, 0),
                ["hyper_train"] = blank is IHyperTrain
                    ? new JsonArray(false, false, false, false, false, false)
                    : new JsonArray(),
                ["hidden_power"] = 0,
                ["nature_id"] = 0,
                ["nature_name"] = strings.natures[0],
                ["relearn"] = new JsonArray(0, 0, 0, 0),
                ["pp_ups"] = new JsonArray(0, 0, 0, 0),
                ["pp_ups_available"] = Legal.IsPPUpAvailable(blank),
                ["record_flags"] = blank is ITechRecord ? 0 : (int?)null,
                ["move_shop"] = blank is IMoveShop8Mastery ? 0 : (int?)null,
                ["mastered"] = blank is IMoveShop8Mastery ? false : (bool?)null,
                ["height"] = blank is IScaledSize ? 0 : (byte?)null,
                ["weight"] = blank is IScaledSize ? 0 : (byte?)null,
                ["scale"] = blank is IScaledSize3 ? 0 : (byte?)null,
                ["cp"] = blank is ICombatPower ? 0 : (int?)null,
                ["size_class"] = "",
                ["dynamax"] = blank is PK8 ? 0 : (byte?)null,
                ["gigantamax"] = blank is PK8 ? false : (bool?)null,
                ["tera_original"] = blank is ITeraType ? 0 : (int?)null,
                ["tera_override"] = blank is ITeraType ? TeraTypeUtil.OverrideNone : (int?)null,
                ["types"] = typesJson,
            };
            return new JsonObject
            {
                ["forms"] = forms,
                // Alcremie's sweets; the names are the app's.
                ["sweets"] = species == (ushort)PKHeX.Core.Species.Alcremie && blank is IFormArgument ? Wish.Sweets : 0,
                ["gigantamax"] = blank is IGigantamax && Gigantamax.CanToggle(species, form),
                // Zacian, Zamazenta and Eternatus never Dynamax.
                ["dynamax"] = blank is IDynamaxLevel d && d.CanHaveDynamaxLevel(blank),
                ["natures"] = natures,
                ["abilities"] = allowIllegal && game.Context != EntityContext.Gen9a && blank.Format >= 6
                    ? Names(game, "abilities")["names"]!.DeepClone() : abilities,
                ["gender"] = detail.Gender,
                ["gendered"] = !detail.Genderless && !detail.OnlyFemale && !detail.OnlyMale,
                ["effort"] = effort,
                ["base"] = new JsonObject { ["hp"] = detail.HP, ["atk"] = detail.ATK, ["def"] = detail.DEF,
                                            ["spa"] = detail.SPA, ["spd"] = detail.SPD, ["spe"] = detail.SPE },
                ["pp_ups_available"] = Legal.IsPPUpAvailable(blank),
                ["alpha_available"] = blank is IAlpha,
                ["held"] = Names(game, "held")["names"]!.DeepClone(),
                ["balls"] = allowIllegal ? Names(game, "balls")["names"]!.DeepClone() : balls,
                ["tera_types"] = teras,
                ["details"] = draft,
            };
        }

        (GameVersion[], SimpleTrainerInfo) Trainer(Game game, JsonObject request)
        {
            var t = request["trainer"]!.AsObject();
            var versions = game.Versions;
            if ((string?)request["version"] is { Length: > 0 } v)
            {
                if (!Enum.TryParse<GameVersion>(v, out var chosen) || !versions.Contains(chosen))
                    throw new ArgumentException("This version is incompatible with the selected game.");
                // "only_version": the trainer's own game alone, as a gift made for a receiving player (docs/gift_simulated.md).
                versions = (bool?)request["only_version"] ?? false ? [chosen] : [chosen, .. versions.Where(x => x != chosen)];
            }
            return (versions, new SimpleTrainerInfo(versions[0])
            {
                OT = (string)t["ot"]!, TID16 = checked((ushort)(int)t["tid"]!), SID16 = checked((ushort)(int)t["sid"]!),
                Language = (int)t["language"]!, Gender = (byte)(int)t["gender"]!,
            });
        }

        JsonObject Make(Game game, JsonObject request, bool forge = true)
        {
            var species = checked((ushort)(int)request["species"]!);
            var first = FirstForm(game, species);
            if (first is null)
                throw new ArgumentException("This species is absent from the selected game.");
            var level = (int?)request["level"] ?? 0;
            if (level < 0 || level > 100)
                throw new ArgumentException("Level must be between 0 and 100.");
            var shiny = (bool?)request["shiny"] ?? false;
            var nickname = (string?)request["nickname"] ?? "";
            var wish = Wish.From(request["options"] as JsonObject);
            // A request that names no form takes the first that builds: Sword/Shield holds Zygarde only in its Power
            // Construct forms, Scarlet/Violet Ursaluna only as Bloodmoon.
            if (wish.Form is null)
            {
                InvalidOperationException? refused = null;
                for (var f = first ?? (byte)0; f < game.FormCount(species); f++)
                {
                    if (!game.Present(species, f))
                        continue;
                    var probe = request.DeepClone().AsObject();
                    if (probe["options"] is not JsonObject options)
                        probe["options"] = options = [];
                    options["form"] = (int)f;
                    try
                    {
                        return Make(game, probe, false);
                    }
                    catch (InvalidOperationException e)
                    {
                        refused ??= e;
                    }
                }
                if (!allowIllegal)
                    throw refused!;
                var forged = request.DeepClone().AsObject();
                if (forged["options"] is not JsonObject chosen)
                    forged["options"] = chosen = [];
                chosen["form"] = (int)(first ?? 0);
                return Make(game, forged);
            }
            var form = wish.Form.Value;
            if (!game.Present(species, form))
                throw new ArgumentException("This form is absent from the selected game.");
            // SetNickname cuts a longer name without saying so; the record would not carry what was asked.
            if (nickname.Length > game.Blank().MaxStringLengthNickname)
                throw new ArgumentException($"A nickname is at most {game.Blank().MaxStringLengthNickname} characters in this game.");
            var (versions, trainer) = Trainer(game, request);
            var blank = game.Blank();
            blank.Species = species;
            blank.Form = form;
            // Encounters are matched on the blank's gender: a female-only Vespiquen comes only from a female Combee.
            var detail = game.Table.GetFormEntry(species, form);
            var gender = detail.OnlyFemale ? Gender.Female : detail.OnlyMale ? Gender.Male
                : detail.Genderless ? Gender.Random : wish.Gender ?? Gender.Random;
            if (gender != Gender.Random)
                blank.Gender = (byte)gender;
            string? firstProblem = null, firstUnmet = null;
            var lowest = int.MaxValue;
            var shinyLocked = false;
            // The first encounter that stays legal with the requested level, shininess and nickname wins.
            // The first pass takes encounters as they come; the second lets an evolved Pokemon climb to its evolution level.
            // A requested mark can live only on some encounters (weather, time, personality...), so
            // search the complete list instead of the normal first-80 slice.
            var encounters = Encounters(blank, trainer, wish.Moves, versions,
                                        wish.Mark is { Length: > 0 } || wish.Encounter is not null ? int.MaxValue : 80,
                                        e => (wish.Alpha is not { } alpha || IsAlpha(e) == alpha)
                                             && (wish.Encounter is null || EncounterKey(e) == wish.Encounter));
            // A requested encounter mark rules out most slots before any roll: skip them up front
            // instead of rolling eight times just to have legality reject the same mark each time.
            var requestedMark = default(RibbonIndex);
            PKM? markProbe = null;
            if (wish.Mark is { Length: > 0 } markName
                && markName.StartsWith("RibbonMark")
                && Enum.TryParse("Mark" + markName["RibbonMark".Length..], out requestedMark)
                && requestedMark is >= RibbonIndex.MarkLunchtime and <= RibbonIndex.MarkSlump)
            {
                markProbe = blank.Clone();
                markProbe.Ball = (byte)Ball.Poke;
                markProbe.MetLevel = 100;
            }
            foreach (var climb in new[] { false, true })
            {
                foreach (var encounter in encounters)
                {
                    if (encounter is not IEncounterConvertible convertible)
                        continue;
                    if (markProbe is not null
                        && (!MarkRules.IsEncounterMarkAllowed(encounter, markProbe)
                            || !MarkRules.IsEncounterMarkValid(requestedMark, markProbe, encounter)))
                        continue;
                    if (climb && (level > 0 || encounter.Species == species))
                        continue;
                    if (level > 0 && encounter.LevelMin > level)
                    {
                        lowest = Math.Min(lowest, encounter.LevelMin);
                        continue;
                    }
                    if (shiny && encounter.Shiny == Shiny.Never)
                    {
                        shinyLocked = true;
                        continue;
                    }
                    // Shininess is chosen while the encounter builds its PID: a Gen 3 to 5 PID rewritten afterwards
                    // no longer matches the RNG frame the legality check expects.
                    var criteria = wish.Criteria(detail) with { Gender = gender };
                    if (shiny)
                        criteria = criteria with { Shiny = Shiny.Always };
                    // The PID, IVs and, for a wild slot, the level are rolled at random; a roll can be refused or land
                    // above the level asked for, so an encounter gets several. A roll above the level costs no legality
                    // check and is not one of the eight: a slot straddling the level misses it often.
                    PKM? built = null, mendable = null;
                    for (int roll = 0, tries = 0; roll < 8 && tries < 64 && built is null; tries++)
                    {
                        var rolled = convertible.ConvertToPKM(trainer, criteria);
                        if (rolled is PK3 unown && convertible is EncounterSlot3 { Species: (ushort)PKHeX.Core.Species.Unown } tanoby)
                            Tanoby(unown, tanoby, form, shiny, criteria);
                        if (convertible is MysteryGift gift)
                            ApplyGiftFixes(gift, rolled);
                        if (level != 0 && rolled.CurrentLevel > level && rolled.GetType() == blank.GetType())
                            continue;
                        roll++;
                        if (rolled.GetType() != blank.GetType())
                            continue;
                        if (new LegalityAnalysis(rolled).Valid)
                            built = rolled;
                        // A gift of the species asked for can be invalid as generated (a missing handler or HOME tracker).
                        else if (rolled.Species == species)
                            mendable ??= rolled;
                    }
                    built ??= mendable;
                    if (built is null)
                        continue;
                    // An egg or a pre-evolution encounter is evolved into the species asked for.
                    var evolved = built.Species != species;
                    if (evolved)
                    {
                        built.Species = species;
                        built.ClearNickname();
                        if (detail.Genderless)
                            built.Gender = EntityGender.Genderless;
                        // A Galarian Farfetch'd (form 1) becomes Sirfetch'd, which has only form 0.
                        built.Form = form < detail.FormCount ? form : (byte)0;
                    }
                    if (level > 0 && level < built.CurrentLevel)
                        continue;
                    var start = Math.Max(level, built.CurrentLevel);
                    if (!climb)
                    {
                        if (Try(start) is { } made)
                            return made;
                        continue;
                    }
                    // An evolved Pokemon left at the level it was caught at can be below its evolution level: climb to the
                    // lowest legal level. In 231 of 233 such climbs every level above it was legal too, so level 100 decides
                    // (docs/architecture.md, Encounter order).
                    if (Try(100) is not { } top)
                        continue;
                    var (low, high) = (start, 100);
                    while (low < high)
                    {
                        var mid = (low + high) / 2;
                        if (Try(mid) is { } made)
                            (top, high) = (made, mid);
                        else
                            low = mid + 1;
                    }
                    return top;

                    // The generator rolls shiny now and then: a plain request tries it cleared first, then as rolled.
                    JsonObject? Try(int lv) => !shiny && built.IsShiny ? TryAs(lv, true) ?? TryAs(lv, false) : TryAs(lv, false);

                    JsonObject? TryAs(int lv, bool plain)
                    {
                        var pk = built.Clone();
                        if (plain)
                            pk.SetIsShiny(false);
                        if (lv > pk.CurrentLevel)
                            pk.CurrentLevel = (byte)lv;
                        // A form the player changes (Rotom's appliances) is caught as another.
                        if (pk.Form != form && FormInfo.IsFormChangeable(species, pk.Form, form, game.Context, pk.Context))
                            pk.Form = form;
                        if (shiny && !pk.IsShiny)
                            pk.SetIsShiny(true);
                        if (nickname.Length > 0)
                            pk.SetNickname(nickname);
                        wish.Apply(pk);
                        if (wish.Mark is { Length: > 0 })
                            ApplyMark(pk, wish.Mark);
                        var la = Mend(pk, evolved, encounter, trainer, wish);
                        if (evolved || pk.CurrentLevel > built.CurrentLevel)
                            (pk, la) = Learned(pk, la, encounter, wish, game.Versions[0]);
                        ApplyDetails(pk, wish.Details);
                        la = Refresh(pk, wish);
                        var unmet = wish.Unmet(pk, strings);
                        if (Accepted(pk, la) && unmet is null)
                        {
                            (pk, la) = Handed(pk, trainer, la);
                            return Describe(game, pk, la, details: true);
                        }
                        if (unmet is null)
                            firstProblem ??= la.Report(displayLanguage);
                        else
                            firstUnmet ??= unmet;
                        return null;
                    }
                }
            }
            if (allowIllegal && forge)
                return Forged(game, request, blank, species, form, level, shiny, nickname, wish);
            var name = strings.specieslist[species];
            throw new InvalidOperationException(firstProblem is not null
                ? $"No legal {name} with these choices. {firstProblem}"
                : firstUnmet is not null
                    ? $"No legal {name} in this game has {firstUnmet}."
                : lowest != int.MaxValue
                    ? $"{name} cannot be lower than level {lowest} in this game."
                    : shinyLocked
                        ? $"{name} cannot be shiny in this game."
                    : encounters.Count == 0 && wish.Encounter is not null
                        ? $"This encounter cannot give {name} with these moves."
                        : wish.Moves.Length > 1
                            ? $"No legal {name} in this game can know these moves together."
                            : $"PKHeX has no legal {name} for this game.");
        }

        // What was asked for with no legality check, on the record of an encounter: of the species, or of the first
        // the game has, for its met data. Only a build no legal Pokemon can satisfy comes here.
        JsonObject Forged(Game game, JsonObject request, PKM blank, ushort species, byte form, int level, bool shiny,
                          string nickname, Wish wish)
        {
            var (versions, trainer) = Trainer(game, request);
            PKM? Base(PKM template)
            {
                foreach (var encounter in Encounters(template, trainer, ReadOnlyMemory<ushort>.Empty, versions))
                    if (encounter is IEncounterConvertible convertible && !encounter.IsEgg
                        && convertible.ConvertToPKM(trainer) is var pk && pk.GetType() == blank.GetType())
                        return pk;
                return null;
            }
            var made = Base(blank);
            for (ushort s = 1; made is null && s <= game.Table.MaxSpeciesID; s++)
                if (FirstForm(game, s) is { } f)
                {
                    var other = game.Blank();
                    other.Species = s;
                    other.Form = f;
                    made = Base(other);
                }
            if (made is null)
                throw new InvalidOperationException($"PKHeX has no record to start {strings.specieslist[species]} from.");
            made.Species = species;
            made.Form = form;
            made.ClearNickname();
            made.Gender = made.GetSaneGender();
            if (made.Format >= 6)
                made.RefreshAbility(0);
            made.CurrentLevel = (byte)(level > 0 ? level : Math.Max((int)made.CurrentLevel, 50));
            made.MetLevel = Math.Min(made.MetLevel, made.CurrentLevel);
            if (nickname.Length > 0)
                made.SetNickname(nickname);
            wish.Force(made, shiny);
            made.HealPP();
            made.ResetPartyStats();
            if (made is PB7 pb7)
            {
                pb7.ResetPartyStats();
                ResetSizes(pb7);
            }
            made.RefreshChecksum();
            return Describe(game, made, new LegalityAnalysis(made), details: true);
        }

        // The visible choices of a finished record, as the encounter builder takes them. Technical
        // fields and the encounter's location stay PKHeX's to rebuild.
        JsonObject SourceOptions(PKM source, Game game)
        {
            static string Stat(int index) => index switch
            {
                0 => "hp", 1 => "atk", 2 => "def", 3 => "spa", 4 => "spd", _ => "spe",
            };
            static int BattleIndex(int index) => index switch { 3 => 4, 4 => 5, 5 => 3, _ => index };
            static int SourceIV(PKM pk, int index) => index switch
            {
                0 => pk.IV_HP, 1 => pk.IV_ATK, 2 => pk.IV_DEF,
                3 => pk.IV_SPA, 4 => pk.IV_SPD, _ => pk.IV_SPE,
            };
            var options = new JsonObject
            {
                ["form"] = (int)source.Form,
                ["nature"] = (int)source.Nature,
                ["ball"] = (int)source.Ball,
                ["friendship"] = (int)source.OriginalTrainerFriendship,
            };
            if (source.Format >= 8)
                options["stat_nature"] = (int)source.StatAlignment;
            if (game.Context != EntityContext.Gen9a)
                options["ability"] = (int)source.Ability;
            if (source.HeldItem != 0)
                options["held_item"] = (int)source.HeldItem;
            var detail = game.Table.GetFormEntry(source.Species, source.Form);
            if (!detail.Genderless && !detail.OnlyFemale && !detail.OnlyMale)
                options["gender"] = (int)source.Gender;
            var moves = new JsonArray();
            foreach (var move in source.Moves)
                if (move != 0)
                    moves.Add((JsonNode?)(int)move);
            options["moves"] = moves;
            var ivs = new JsonObject();
            for (var i = 0; i < 6; i++)
                ivs[Stat(i)] = source is IHyperTrain trained && trained.IsHyperTrained(BattleIndex(i))
                    ? 31 : SourceIV(source, i);
            options["ivs"] = ivs;
            var effort = new JsonObject();
            var effortValues = Battle(source)["effort"]!.AsArray();
            for (var i = 0; i < 6; i++)
                effort[Stat(i)] = (int)effortValues[i]!;
            options["effort"] = effort;
            if (source is ITeraTypeReadOnly tera)
                options["tera"] = (int)tera.TeraType;
            if (source is IAlphaReadOnly alpha)
                options["alpha"] = alpha.IsAlpha;
            if (source is IFormArgument argument && source.Species == (ushort)PKHeX.Core.Species.Alcremie)
                options["sweet"] = (int)argument.FormArgument;
            if (source is IGigantamax gmax)
                options["gigantamax"] = gmax.CanGigantamax;
            if (source is IDynamaxLevel dynamax)
                options["dynamax_level"] = (int)dynamax.DynamaxLevel;
            var ppUps = new[] { source.Move1_PPUps, source.Move2_PPUps, source.Move3_PPUps, source.Move4_PPUps };
            var anyPPUp = false;
            var allMaxPP = true;
            for (var i = 0; i < 4; i++)
            {
                var move = source.Moves[i];
                if (move == 0 || !Legal.IsPPUpAvailable(move))
                    continue;
                anyPPUp = true;
                if (ppUps[i] < 3)
                    allMaxPP = false;
            }
            if (anyPPUp && allMaxPP)
                options["max_pp"] = true;
            return options;
        }

        // Rebuild a finished template for another trainer.  The visible details of the source are
        // requested from the encounter builder; technical fields stay PKHeX's to repair.  PLA and
        // Z-A can keep exact IVs without the old PID/IV correlation; the other modern games use
        // Hyper Training when the exact IV roll cannot be rebuilt for this trainer.
        JsonObject Remake(Game game, JsonObject request)
        {
            var source = Parse(game, Convert.FromBase64String((string)request["data"]!));
            if (!source.ChecksumValid)
                throw new InvalidDataException("The Pokemon checksum is invalid.");
            if (!Accepted(source, new LegalityAnalysis(source)))
                throw new InvalidDataException("The template Pokemon is not legal.");
            var options = SourceOptions(source, game);
            var build = new JsonObject
            {
                ["species"] = (int)source.Species,
                ["level"] = (int)source.CurrentLevel,
                ["shiny"] = source.IsShiny,
                ["trainer"] = request["trainer"]!.DeepClone(),
                ["options"] = options,
            };
            if (source.IsNicknamed)
                build["nickname"] = source.Nickname;
            var wish = Wish.From(options);
            var relaxed = build.DeepClone().AsObject();
            relaxed["options"]!.AsObject().Remove("ivs");
            if (game.Context is EntityContext.Gen8a or EntityContext.Gen9a)
            {
                var made = Make(game, relaxed);
                return PatchRemade(game, made, wish);
            }
            try
            {
                return Make(game, build);
            }
            catch (InvalidOperationException original)
            {
                JsonObject made;
                try
                {
                    made = Make(game, relaxed);
                }
                catch
                {
                    throw original;
                }
                try
                {
                    return PatchRemade(game, made, wish);
                }
                catch (InvalidOperationException)
                {
                    throw original;
                }
            }
        }

        // Rebuild a record with an encounter that can legally carry the requested mark. The source's
        // trainer and visible choices are kept; the encounter is chosen anew, so weather and time
        // marks can move to the right wild slot instead of being refused on the old one.
        JsonObject MatchMark(Game game, JsonObject request)
        {
            var source = Parse(game, Convert.FromBase64String((string)request["data"]!));
            if (!source.ChecksumValid)
                throw new InvalidDataException("The Pokemon checksum is invalid.");
            var mark = (string?)request["mark"] ?? "";
            if (mark.Length == 0)
                throw new ArgumentException("Choose a mark.");
            var trainer = request["trainer"] as JsonObject;
            if (trainer is null)
            {
                trainer = new JsonObject
                {
                    ["ot"] = source.OriginalTrainerName,
                    ["tid"] = (int)source.TID16,
                    ["sid"] = (int)source.SID16,
                    ["language"] = (int)source.Language,
                    ["gender"] = (int)source.OriginalTrainerGender,
                };
            }
            var options = SourceOptions(source, game);
            options["mark"] = mark;
            var build = new JsonObject
            {
                ["species"] = (int)source.Species,
                ["level"] = (int)source.CurrentLevel,
                ["shiny"] = source.IsShiny,
                ["trainer"] = trainer.DeepClone(),
                ["options"] = options,
            };
            if (game.Versions.Contains(source.Version))
                build["version"] = source.Version.ToString();
            if (source.IsNicknamed)
                build["nickname"] = source.Nickname;
            JsonObject Finish(JsonObject made)
            {
                var actual = Parse(game, Convert.FromBase64String((string)made["data"]!));
                made["options"] = SourceOptions(actual, game);
                return made;
            }
            try
            {
                return Finish(Make(game, build));
            }
            catch (InvalidOperationException original)
            {
                // Sword/Shield's overworld encounters are seed-correlated: an arbitrary exact
                // six-IV spread usually cannot coexist with a particular weather mark. The mark
                // and the rest of the visible choices matter more; PKHeX rolls legal IVs and
                // the editor shows the rebuilt values.
                var relaxed = build.DeepClone().AsObject();
                if (relaxed["options"] is JsonObject relaxedOptions)
                    relaxedOptions.Remove("ivs");
                try
                {
                    return Finish(Make(game, relaxed));
                }
                catch (InvalidOperationException)
                {
                    // An egg or a level below the species' wild minimum cannot carry a wild
                    // encounter mark. Let PKHeX choose the encounter's own legal level when
                    // the requested level has no matching wild encounter.
                    if (source.CurrentLevel > 0)
                    {
                        var unleveled = relaxed.DeepClone().AsObject();
                        unleveled["level"] = 0;
                        try
                        {
                            return Finish(Make(game, unleveled));
                        }
                        catch (InvalidOperationException)
                        {
                            var exact = build.DeepClone().AsObject();
                            exact["level"] = 0;
                            try
                            {
                                return Finish(Make(game, exact));
                            }
                            catch (InvalidOperationException)
                            {
                                // Report the original level-specific refusal.
                            }
                        }
                    }
                    throw original;
                }
            }
        }

        JsonObject PatchRemade(Game game, JsonObject made, Wish wish)
        {
            static int BattleIndex(int index) => index switch { 3 => 4, 4 => 5, 5 => 3, _ => index };
            static int SourceIV(PKM pk, int index) => index switch
            {
                0 => pk.IV_HP, 1 => pk.IV_ATK, 2 => pk.IV_DEF,
                3 => pk.IV_SPA, 4 => pk.IV_SPD, _ => pk.IV_SPE,
            };
            var pk = Parse(game, Convert.FromBase64String((string)made["data"]!));
            if (game.Context is EntityContext.Gen8a or EntityContext.Gen9a)
            {
                var ivs = new int[6];
                pk.GetIVs(ivs);
                for (var i = 0; i < 6; i++)
                    if (wish.IVs[i] >= 0)
                        ivs[BattleIndex(i)] = wish.IVs[i];
                pk.SetIVs(ivs);
                wish.ApplyEffort(pk);
            }
            else if (pk is IHyperTrain train)
            {
                if (!train.IsHyperTrainingAvailable() || !pk.Context.IsHyperTrainingAvailable(pk.CurrentLevel))
                    throw new InvalidOperationException("This Pokemon cannot keep its IVs with this trainer.");
                for (var i = 0; i < 6; i++)
                {
                    var wanted = wish.IVs[i];
                    if (wanted < 0)
                        continue;
                    var actual = SourceIV(pk, i);
                    if (actual == wanted)
                        continue;
                    if (wanted == 31 && !train.IsHyperTrained(BattleIndex(i)))
                        train.HyperTrainInvert(BattleIndex(i));
                    else
                        throw new InvalidOperationException("This Pokemon cannot keep its IVs with this trainer.");
                }
                wish.ApplyEffort(pk);
            }
            else
            {
                throw new InvalidOperationException("This Pokemon cannot keep its IVs with this trainer.");
            }
            pk.ResetPartyStats();
            pk.RefreshChecksum();
            var la = new LegalityAnalysis(pk);
            if (!Accepted(pk, la))
                throw new InvalidOperationException(Plain(la));
            return Describe(game, pk, la, details: true);
        }

        // Repairs a built record one step at a time, each step on top of the last, and stops at the first that is legal.
        LegalityAnalysis Mend(PKM pk, bool evolved, IEncounterTemplate encounter, ITrainerInfo trainer, Wish wish)
        {
            var la = Refresh(pk, wish);
            if (Accepted(pk, la))
                return la;
            var repairs = new List<Action>();
            // Event Pokemon that Sword/Shield received only through HOME (Zeraora, Melmetal) carry a HOME tracker.
            // This comes first: a refit would replace the event's fixed moves.
            if (!emptyTracker && encounter is MysteryGift && pk is IHomeTrack { HasTracker: false } home)
                repairs.Add(() => home.Tracker = MadeTracker((ulong)Random.Shared.NextInt64(1, long.MaxValue)));
            // Moves, relearn moves and move flags depend on the species and level just set.
            repairs.Add(() => Refit(pk, wish));
            if (evolved)
                // The ability keeps its slot but names the species it was caught as.
                repairs.Add(() => { pk.RefreshAbility(pk.AbilityNumber >> 1 & 3); Refit(pk, wish); });
            if (pk.HandlingTrainerName.Length == 0)
                repairs.Add(() =>
                {
                    // A trade evolution has been through a trade, and some gifts (Z-A's Magearna) arrive already handled.
                    pk.CurrentHandler = 1;
                    pk.HandlingTrainerName = "POKELDN";
                    pk.HandlingTrainerGender = 0;
                    if (pk is IHandlerLanguage language)
                        language.HandlingTrainerLanguage = (byte)trainer.Language;
                    Refit(pk, wish);
                });
            if (evolved)
            {
                // Evolutions that count something (critical hits, damage taken, Rage Fist uses, coins) start from that count.
                if (FormArgumentUtil.GetFormArgumentMinEvolution(pk.Species, encounter.Species) is var counted and not 0)
                    repairs.Add(() => { FormArgumentUtil.ChangeFormArgument(pk, counted); Refit(pk, wish); });
                // BDSP's Milotic evolves at Beauty 170; poffins that raise Beauty also raise Sheen.
                if (pk is PB8 pb8 && HowEvolved(pk) is { Method: EvolutionType.LevelUpBeauty } beauty)
                    repairs.Add(() =>
                    {
                        pb8.ContestBeauty = (byte)beauty.Argument;
                        pb8.ContestSheen = ContestStatInfo.CalculateMinimumSheen8b(pb8, pb8.Nature, ContestStatInfo.GetReferenceTemplate(encounter));
                    });
            }
            foreach (var repair in repairs)
            {
                try
                {
                    repair();
                }
                catch (IndexOutOfRangeException)
                {
                    // PKHeX's move suggester indexes past a learnset some forms lack; this candidate stays as it was.
                    continue;
                }
                la = Refresh(pk, wish);
                if (Accepted(pk, la))
                    break;
            }
            return la;
        }

        // Tackle at level 100 is legal, so Mend leaves a raised Pokemon its catch-level moves. This takes the species' last
        // four level-up moves, else PKHeX's suggestion, which mixes in pre-evolutions' moves. An event keeps its fixed moves.
        (PKM, LegalityAnalysis) Learned(PKM pk, LegalityAnalysis la, IEncounterTemplate encounter, Wish wish, GameVersion version)
        {
            if (wish.Moves.Length > 0 || encounter is MysteryGift || pk.IsEgg || !Accepted(pk, la))
                return (pk, la);
            var top = new ushort[4];
            GameData.GetLearnSource(version).GetLearnset(pk.Species, pk.Form).SetEncounterMoves(pk.CurrentLevel, top);
            foreach (var moves in new[] { top, null })
            {
                var moved = pk.Clone();
                try
                {
                    Refit(moved, wish, moves);
                }
                catch (IndexOutOfRangeException)
                {
                    continue;   // the learnset gap Mend steps over
                }
                var result = Refresh(moved, wish);
                if (Accepted(moved, result) && wish.Unmet(moved, strings) is null)
                    return (moved, result);
            }
            return (pk, la);
        }

        // The method that turned the species before this one into the record's species, if PKHeX has one.
        static EvolutionMethod? HowEvolved(PKM pk)
        {
            var tree = EvolutionTree.GetEvolutionTree(pk.Context);
            foreach (var (species, form) in tree.Reverse.GetPreEvolutions(pk.Species, pk.Form))
                foreach (var method in tree.Forward.GetForward(species, form).Span)
                    if (method.Species == pk.Species)
                        return method;
            return null;
        }

        // Valid, or invalid only for the HOME tracker the "empty" setting leaves unset [HomeTrackerUtil.IsRequired].
        bool Accepted(PKM pk, LegalityAnalysis la) => la.Valid || emptyTracker && (OnlyTrackerMissing(la) || ValidWithTracker(pk, la));

        // A record judged with the tracker it lacks: PKHeX lets a Pokemon evolve in another HOME game, or keep the
        // ability HOME realigned in Legends Z-A, only with one [EvolutionGroupHOME.CheckAllAdjacent, AbilityVerifier].
        static bool ValidWithTracker(PKM pk, LegalityAnalysis la)
        {
            if (pk is not IHomeTrack { HasTracker: false }
                || !la.Results.Any(r => r.Result == LegalityCheckResultCode.TransferTrackerMissing))
                return false;
            var tracked = pk.Clone();
            ((IHomeTrack)tracked).Tracker = 1;
            HomeSeen(tracked);
            tracked.RefreshChecksum();
            return new LegalityAnalysis(tracked).Valid;
        }

        static bool OnlyTrackerMissing(LegalityAnalysis la)
            => la.Parsed && la.Results.Any(r => !r.Valid)
               && la.Results.All(r => r.Valid || r.Result == LegalityCheckResultCode.TransferTrackerMissing)
               && la.Info.Moves.All(m => m.Valid) && la.Info.Relearn.All(m => m.Valid);

        // A name a game refuses on an otherwise legal Pokemon is cut to the longest form PKHeX accepts;
        // a refused nickname goes back to the species name. Changed in place only when that makes it legal.
        JsonArray RepairNames(PKM pk, LegalityAnalysis la)
        {
            var notes = new JsonArray();
            var bad = la.Results.Where(r => !r.Valid).ToArray();
            if (Accepted(pk, la) || !la.Parsed
                || !bad.Any(r => r.Identifier is CheckIdentifier.Trainer or CheckIdentifier.Nickname))
                return notes;
            var generation = la.EncounterOriginal.Generation;
            var (ot, nickname, nicknamed) = (pk.OriginalTrainerName, pk.Nickname, pk.IsNicknamed);
            var otTrash = pk.OriginalTrainerTrash.ToArray();
            var nickTrash = pk.NicknameTrash.ToArray();
            if (bad.Any(r => r.Identifier == CheckIdentifier.Trainer))
            {
                var max = Legal.GetMaxLengthOT(generation, (LanguageID)pk.Language);
                var cut = ot.Length > max ? ot[..max] : ot;
                var digits = TrainerNameVerifier.GetMaxNumberCount(generation);
                if (TrainerNameVerifier.ContainsTooManyNumbers(cut, generation))
                {
                    var kept = 0;
                    cut = string.Concat(cut.Where(c => !char.IsNumber(c) || kept++ < digits));
                }
                if (cut.Length > 0 && cut != ot)
                {
                    pk.OriginalTrainerTrash.Clear();
                    pk.OriginalTrainerName = cut;
                    notes.Add((JsonNode?)(cut.Count(char.IsNumber) < ot[..Math.Min(ot.Length, max)].Count(char.IsNumber)
                        ? $"Its original trainer name {ot} became {cut}: the game takes at most {max} characters and {digits} digits."
                        : $"Its original trainer name {ot} became {cut}: the game takes at most {max} characters."));
                }
            }
            if (nicknamed && bad.Any(r => r.Identifier == CheckIdentifier.Nickname))
            {
                pk.NicknameTrash.Clear();
                pk.ClearNickname();
                notes.Add((JsonNode?)$"Its nickname {nickname} went back to {pk.Nickname}: the game would not take it.");
            }
            pk.RefreshChecksum();
            if (notes.Count > 0 && Accepted(pk, new LegalityAnalysis(pk)))
                return notes;
            pk.OriginalTrainerName = ot;
            pk.Nickname = nickname;
            otTrash.CopyTo(pk.OriginalTrainerTrash);
            nickTrash.CopyTo(pk.NicknameTrash);
            pk.IsNicknamed = nicknamed;
            pk.RefreshChecksum();
            return [];
        }

        ulong MadeTracker(ulong tracker)
        {
            madeTrackers.Add(tracker);
            return tracker;
        }

        LegalityAnalysis Refresh(PKM pk, Wish? wish = null)
        {
            // AVs at the legal floor for the levels gained, never PKHeX's suggested 200s; a record's higher AVs stay.
            if (pk is PB7 pb7)
            {
                Span<byte> kept = stackalloc byte[6], floor = stackalloc byte[6];
                wish?.ApplyEffort(pk);
                pb7.AwakeningGetVisual(kept);
                AwakeningUtil.SetExpectedMinimumAVs(pb7, floor);
                for (var i = 0; i < 6; i++)
                    kept[i] = Math.Max(kept[i], floor[i]);
                pb7.AwakeningSetVisual(kept);
                ResetSizes(pb7);
            }
            pk.ResetPartyStats();
            pk.RefreshChecksum();
            return new LegalityAnalysis(pk);
        }

        // Let's Go computes a Pokemon's height and weight, except on HOME's Meltan (card 9028), which keeps the ones HOME
        // gave it [MiscVerifierPB7].
        static void ResetSizes(PB7 pb7)
        {
            pb7.ResetCalculatedValues();
            if (pb7.Species == (ushort)PKHeX.Core.Species.Meltan
                && new LegalityAnalysis(pb7).EncounterMatch is WB7 { IsHeightWeightFixed: true } card)
            {
                pb7.HeightAbsolute = card.GetHomeHeightAbsolute();
                pb7.WeightAbsolute = card.GetHomeWeightAbsolute();
            }
        }

        void Refit(PKM pk, Wish wish, ushort[]? moves = null)
        {
            // Moves the request names stay; PKHeX suggests the rest.
            if (moves is not null)
                pk.SetMoves(moves);
            else if (wish.Moves.Length > 0)
                pk.SetMoves(wish.Moveset());
            else
                pk.SetMoveset();
            pk.SetRelearnMoves(new LegalityAnalysis(pk));
            if (wish.MaxPP && !pk.IsEgg && Legal.IsPPUpAvailable(pk))
                pk.SetMaximumPPUps();
            Permit(pk);
            if (pk is PA8 pa8)
            {
                pa8.ResetHeight();
                pa8.ResetWeight();
            }
        }

        void Permit(PKM pk)
        {
            // A TM or TR move the suggested moveset holds is legal only with its record flag (Sword/Shield's TRs).
            if (pk is ITechRecord record)
                record.SetRecordFlags(pk, TechnicalRecordApplicatorOption.LegalCurrent);
            if (pk is IPlusRecord plus && pk.PersonalInfo is IPermitPlus permit)
                PlusRecordApplicator.SetPlusFlags(plus, pk, permit, PlusRecordApplicatorOption.LegalCurrent);
            if (pk is IMoveShop8Mastery shop)
                shop.SetMoveShopFlags(pk);
        }

        // PKHeX's report as a player reads it: the per-move lines folded into one, each problem once.
        string Plain(LegalityAnalysis la)
        {
            var lines = new List<string>();
            var moves = la.Info.Moves.Count(m => !m.Valid);
            if (moves > 0)
                lines.Add(moves == 1 ? "One of its moves is not legal." : $"{moves} of its moves are not legal.");
            var previousStrings = GameInfo.Strings;
            string[] original;
            try
            {
                GameInfo.Strings = english;
                original = la.Report().Split('\n');
            }
            finally
            {
                GameInfo.Strings = previousStrings;
            }
            var translated = la.Report(displayLanguage).Split('\n');
            for (var i = 0; i < original.Length; i++)
            {
                var raw = original[i];
                var line = (i < translated.Length ? translated[i] : raw).Trim();
                if (line.Length == 0 || Regex.IsMatch(raw.Trim(), @"^Invalid (Relearn )?Move \d+:"))
                    continue;
                if (line.StartsWith("Invalid: "))
                    line = line["Invalid: ".Length..];
                if (!lines.Contains(line))
                    lines.Add(line);
            }
            return string.Join("\n", lines);
        }

        PKM Parse(Game game, byte[] data)
        {
            if (game.Context == EntityContext.Gen7b && data.Length == 0xE8)
                data = [.. data, .. new byte[0x104 - data.Length]];
            var pk = EntityFormat.GetFromBytes(data, game.Context)
                     ?? throw new InvalidDataException($"{data.Length} bytes are not a Pokemon of this game.");
            if (pk.GetType() != game.Blank().GetType())
                throw new InvalidDataException($"Expected {game.Blank().GetType().Name}, received {pk.GetType().Name}.");
            return pk;
        }

        // Whose a Pokemon is, read with no legality check, for a gift made for the save that offers it
        // (docs/gift_simulated.md, Made for the receiving player): its original trainer, its current handler (0 while
        // still with that trainer), the handler's name, gender and language, and the version it came from.
        JsonObject Owner(Game game, byte[] data)
        {
            var pk = Parse(game, data);
            if (!pk.ChecksumValid)
                throw new InvalidDataException("The Pokemon checksum is invalid.");
            return new JsonObject
            {
                ["species"] = pk.Species,
                ["shiny"] = pk.IsShiny,
                ["egg"] = pk.IsEgg,
                ["ot"] = pk.OriginalTrainerName,
                ["tid"] = pk.TID16,
                ["sid"] = pk.SID16,
                ["gender"] = pk.OriginalTrainerGender,
                ["language"] = pk.Language,
                ["handler"] = pk.CurrentHandler,
                ["ht_name"] = pk.HandlingTrainerName,
                ["ht_gender"] = pk.HandlingTrainerGender,
                ["ht_language"] = pk is IHandlerLanguage handler ? handler.HandlingTrainerLanguage : 0,
                ["version"] = (int)pk.Version,
            };
        }

        // Every mark the record's format carries. A mark legal on this record is usable now; an
        // encounter-roll mark (weather, time, personality...) may be matchable on another wild
        // encounter; the rest stay visible but unavailable. A worn mark that cannot be removed is fixed.
        JsonObject MarkList(Game game, byte[] data)
        {
            var pk = Parse(game, data);
            var analysis = new LegalityAnalysis(pk);
            var accepted = Accepted(pk, analysis);
            var list = new JsonArray();
            var matchCache = new Dictionary<string, bool>();
            bool? sharedEncounterMatch = null;

            // A full LegalityAnalysis re-searches encounters and moves for every copy. Moving a mark
            // only changes ribbon/mark checks unless the mark steers encounter selection, so run the
            // cheap verifiers first and keep the full analysis for the cases that can change a match.
            bool FastAccepted(PKM candidate)
            {
                Span<RibbonResult> results = stackalloc RibbonResult[RibbonVerifier.MaxRibbonCount];
                var args = new RibbonVerifierArguments(candidate, analysis.EncounterMatch,
                                                       analysis.Info.EvoChainsAllGens);
                if (RibbonVerifier.GetRibbonResults(args, results) != 0)
                    return false;
                if (candidate is not IRibbonIndex marks)
                    return true;
                if (candidate is IRibbonSetAffixed { AffixedRibbon: >= 0 } affixed
                    && !marks.GetRibbonIndex((RibbonIndex)affixed.AffixedRibbon))
                    return false;
                if (!MarkRules.IsEncounterMarkAllowed(analysis.EncounterOriginal, candidate))
                {
                    for (var mark = RibbonIndex.MarkLunchtime; mark <= RibbonIndex.MarkSlump; mark++)
                    {
                        if (marks.GetRibbon((int)mark))
                            return false;
                    }
                }
                else
                {
                    var one = false;
                    for (var mark = RibbonIndex.MarkLunchtime; mark <= RibbonIndex.MarkSlump; mark++)
                    {
                        if (!marks.GetRibbon((int)mark))
                            continue;
                        if (one || !MarkRules.IsEncounterMarkValid(mark, candidate, analysis.EncounterMatch))
                            return false;
                        one = true;
                    }
                }
                if (candidate.IsEgg && candidate is IRibbonSetAffixed { AffixedRibbon: not -1 })
                    return false;
                return analysis.EncounterMatch is not IEncounterMarkExtra extra
                       || !extra.IsMissingExtraMark(candidate, out _);
            }
            bool NeedsFullAnalysis(string propertyName)
            {
                var encounter = analysis.EncounterMatch;
                if (encounter is EncounterStatic8N or EncounterStatic8ND or EncounterStatic8U or EncounterStatic8NC)
                    return true;
                if (!IsEncounterRollMark(propertyName, out var index))
                    return propertyName == "RibbonMarkAlpha";
                if (encounter is EncounterSlot8 or EncounterStatic8)
                    return index is (>= RibbonIndex.MarkCloudy and <= RibbonIndex.MarkMisty)
                        or RibbonIndex.MarkCurry or RibbonIndex.MarkFishing;
                if (encounter is EncounterSlot9)
                    return index is (>= RibbonIndex.MarkLunchtime and <= RibbonIndex.MarkDawn)
                        or (>= RibbonIndex.MarkCloudy and <= RibbonIndex.MarkMisty);
                if (encounter is EncounterOutbreak9)
                    return index is >= RibbonIndex.MarkCloudy and <= RibbonIndex.MarkMisty;
                if (encounter is EncounterStatic9)
                    return false;
                return true;
            }
            bool CandidateAccepted(PKM candidate, RibbonInfo ribbon)
            {
                if (NeedsFullAnalysis(ribbon.Name))
                    return Accepted(candidate, new LegalityAnalysis(candidate));
                return FastAccepted(candidate);
            }
            bool CanMatch(string markId)
            {
                if (!accepted)
                    return false;
                if (matchCache.TryGetValue(markId, out var known))
                    return known;
                bool result;
                try
                {
                    var request = new JsonObject
                    {
                        ["data"] = Convert.ToBase64String(data),
                        ["mark"] = markId,
                    };
                    MatchMark(game, request);
                    result = true;
                }
                catch
                {
                    result = false;
                }
                matchCache[markId] = result;
                return result;
            }
            bool SharedEncounterMatch()
            {
                sharedEncounterMatch ??= CanMatch("RibbonMarkRowdy");
                return sharedEncounterMatch.Value;
            }
            static bool IsEncounterRollMark(string propertyName, out RibbonIndex index)
            {
                index = default;
                return propertyName.StartsWith("RibbonMark")
                    && Enum.TryParse("Mark" + propertyName["RibbonMark".Length..], out index)
                    && index is >= RibbonIndex.MarkLunchtime and <= RibbonIndex.MarkSlump;
            }
            static bool IsSharedEncounterMark(RibbonIndex index) =>
                index is >= RibbonIndex.MarkUncommon and <= RibbonIndex.MarkSlump;
            static bool IsMatchProbeMark(RibbonIndex index) =>
                index is >= RibbonIndex.MarkLunchtime and <= RibbonIndex.MarkSlump
                    or RibbonIndex.MarkAlpha or RibbonIndex.MarkMightiest or RibbonIndex.MarkTitan;
            foreach (var ribbon in Marks(pk))
            {
                if (!strings.Ribbons.GetNameSafe(ribbon.Name, out var name))
                    continue;
                var worn = GetRibbon(pk, ribbon) != 0;
                var legal = worn && accepted;
                if (accepted && !worn)
                {
                    var copy = pk.Clone();
                    ClearMarks(copy);
                    SetRibbon(copy, ribbon, 1);
                    copy.RefreshChecksum();
                    legal = CandidateAccepted(copy, ribbon);
                }
                var fixedMark = false;
                if (worn)
                {
                    var copy = pk.Clone();
                    ClearMarks(copy);
                    copy.RefreshChecksum();
                    fixedMark = accepted && !Accepted(copy, new LegalityAnalysis(copy));
                }
                var matchable = legal;
                if (!legal && !worn && accepted
                    && IsEncounterRollMark(ribbon.Name, out var index)
                    && IsMatchProbeMark(index))
                    matchable = IsSharedEncounterMark(index) ? SharedEncounterMatch()
                        : CanMatch(ribbon.Name);
                list.Add((JsonNode?)new JsonObject
                {
                    ["id"] = ribbon.Name,
                    ["name"] = name,
                    ["value"] = worn,
                    ["legal"] = legal,
                    ["fixed"] = fixedMark,
                    ["matchable"] = matchable,
                });
            }
            return new JsonObject { ["marks"] = list };
        }

        // Marks share PKHeX's ribbon fields; every one of them is named RibbonMark in the format.
        static IEnumerable<RibbonInfo> Marks(PKM pk) =>
            RibbonInfo.GetRibbonInfo(pk).Where(r => r.Name.StartsWith("RibbonMark"));

        // Ordinary ribbons stay apart from marks; a Gen 3 record does not carry the Gen 4 memory counters.
        static IEnumerable<RibbonInfo> Ribbons(PKM pk) =>
            RibbonInfo.GetRibbonInfo(pk).Where(r => !r.Name.StartsWith("RibbonMark")
                && !(pk is G3PKM && r.Name.StartsWith("RibbonCountMemory")));

        static int RibbonTop(RibbonInfo ribbon) => ribbon.Type == RibbonValueType.Boolean ? 1
            : ribbon.Name.StartsWith("RibbonCountG3") ? 4
            : ribbon.Name == "RibbonCountMemoryContest" ? 40 : 8;

        JsonObject RibbonList(Game game, byte[] data)
        {
            var pk = Parse(game, data);
            var accepted = Accepted(pk, new LegalityAnalysis(pk));
            bool Legal(RibbonInfo ribbon, int value)
            {
                var copy = pk.Clone();
                SetRibbon(copy, ribbon, value);
                copy.RefreshChecksum();
                return Accepted(copy, new LegalityAnalysis(copy));
            }
            var list = new JsonArray();
            foreach (var ribbon in Ribbons(pk))
            {
                if (!strings.Ribbons.GetNameSafe(ribbon.Name, out var name))
                    continue;
                var have = GetRibbon(pk, ribbon);
                var top = RibbonTop(ribbon);
                var legal = have;
                if (accepted)
                    for (var value = top; value > have; value--)
                        if (Legal(ribbon, value))
                        {
                            legal = value;
                            break;
                        }
                if (have == 0 && legal == 0 && !allowIllegal)
                    continue;
                list.Add((JsonNode?)new JsonObject
                {
                    ["id"] = ribbon.Name,
                    ["name"] = name,
                    ["value"] = have,
                    ["top"] = top,
                    ["legal"] = legal,
                    ["fixed"] = have > 0 && accepted && !Legal(ribbon, 0),
                });
            }
            return new JsonObject { ["ribbons"] = list };
        }

        static int GetRibbon(PKM pk, RibbonInfo ribbon) => ReflectUtil.GetValue(pk, ribbon.Name) switch
        {
            bool value => value ? 1 : 0,
            byte value => value,
            var other => Convert.ToInt32(other),
        };

        static void SetRibbon(PKM pk, RibbonInfo ribbon, int value) =>
            ReflectUtil.SetValue(pk, ribbon.Name,
                ribbon.Type == RibbonValueType.Boolean ? value != 0 : (object)(byte)value);

        static void ClearMarks(PKM pk)
        {
            foreach (var mark in Marks(pk))
                SetRibbon(pk, mark, 0);
        }

        void ApplyMark(PKM pk, string markId)
        {
            ClearMarks(pk);
            if (markId.Length == 0)
                return;
            var mark = Marks(pk).FirstOrDefault(r => r.Name == markId)
                       ?? throw new ArgumentException($"This Pokemon has no mark {markId}.");
            SetRibbon(pk, mark, 1);
        }

        // The advanced editor sends one details object. Only keys present are touched, so applying the
        // panel's unchanged values is harmless. The final legality check still decides the result.
        void ApplyDetails(PKM pk, JsonObject? details)
        {
            if (details is null)
                return;

            static int? Number(JsonObject o, string key) =>
                o[key] is JsonValue value && value.TryGetValue<int>(out var number) ? number : null;
            static bool? Boolean(JsonObject o, string key) =>
                o[key] is JsonValue value && value.TryGetValue<bool>(out var flag) ? flag : null;
            static DateOnly? Date(JsonObject o, string key)
            {
                if (o[key] is not JsonValue value || !value.TryGetValue<string>(out var text) || text.Length == 0)
                    return null;
                return DateOnly.ParseExact(text, "yyyy-MM-dd");
            }

            if (Number(details, "version") is { } version)
                pk.Version = (GameVersion)version;
            if (Number(details, "met_location") is { } metLocation)
                pk.MetLocation = checked((ushort)metLocation);
            if (Number(details, "met_level") is { } metLevel)
                pk.MetLevel = (byte)Math.Clamp(metLevel, 0, 100);
            if (details.ContainsKey("met_date"))
                pk.MetDate = Date(details, "met_date");
            if (Number(details, "egg_location") is { } eggLocation)
                pk.EggLocation = checked((ushort)eggLocation);
            if (details.ContainsKey("egg_date"))
                pk.EggMetDate = Date(details, "egg_date");
            if (Boolean(details, "is_egg") is { } egg)
                pk.IsEgg = egg;
            if (Boolean(details, "fateful") is { } fateful)
                pk.FatefulEncounter = fateful;
            if (Number(details, "battle_version") is { } battle && pk is IBattleVersion battleVersion)
                battleVersion.BattleVersion = (GameVersion)battle;
            if (Number(details, "obedience") is { } obedience && pk is IObedienceLevel obedienceLevel)
                obedienceLevel.ObedienceLevel = (byte)Math.Clamp(obedience, 0, 100);
            if (Number(details, "hatch_counter") is { } hatch)
                pk.OriginalTrainerFriendship = (byte)Math.Clamp(hatch, 0, 255);

            if (details["relearn"] is JsonArray relearn)
            {
                Span<ushort> moves = stackalloc ushort[4];
                for (var i = 0; i < moves.Length && i < relearn.Count; i++)
                    moves[i] = checked((ushort)(int)relearn[i]!);
                pk.SetRelearnMoves(moves);
            }
            if (details["pp_ups"] is JsonArray ppUps)
            {
                var values = new[] { pk.Move1_PPUps, pk.Move2_PPUps, pk.Move3_PPUps, pk.Move4_PPUps };
                for (var i = 0; i < values.Length && i < ppUps.Count; i++)
                    values[i] = (byte)Math.Clamp((int)ppUps[i]!, 0, 3);
                pk.Move1_PPUps = values[0];
                pk.Move2_PPUps = values[1];
                pk.Move3_PPUps = values[2];
                pk.Move4_PPUps = values[3];
            }
            var size = details["size"] as JsonObject ?? details;
            var sizeChanged = false;
            if (Number(size, "height") is { } height && pk is IScaledSize scaledHeight)
            {
                scaledHeight.HeightScalar = (byte)Math.Clamp(height, 0, 255);
                sizeChanged = true;
            }
            if (Number(size, "weight") is { } weight && pk is IScaledSize scaledWeight)
            {
                scaledWeight.WeightScalar = (byte)Math.Clamp(weight, 0, 255);
                sizeChanged = true;
            }
            if (Number(size, "scale") is { } scale && pk is IScaledSize3 scaled)
            {
                scaled.Scale = (byte)Math.Clamp(scale, 0, 255);
                sizeChanged = true;
            }
            if (sizeChanged && pk is IScaledSizeValue value)
            {
                value.ResetHeight();
                value.ResetWeight();
            }
            if (Number(details, "dynamax") is { } dynamax && pk is IDynamaxLevel dynamaxLevel)
                dynamaxLevel.DynamaxLevel = (byte)Math.Clamp(dynamax, 0, 10);
            if (Number(details, "cp") is { } cp && pk is ICombatPower combat)
                combat.Stat_CP = (ushort)Math.Clamp(cp, 0, ushort.MaxValue);
            if (Boolean(details, "gigantamax") is { } gigantamax && pk is IGigantamax gmax)
                gmax.CanGigantamax = gigantamax;
            if (Number(details, "tera_original") is { } teraOriginal && pk is ITeraType tera)
                tera.TeraTypeOriginal = (MoveType)teraOriginal;
            if (Number(details, "tera_override") is { } teraOverride && pk is ITeraType teraOverrideTarget)
                teraOverrideTarget.TeraTypeOverride = (MoveType)teraOverride;
            if (Number(details, "hidden_power") is { } hiddenPower && hiddenPower != pk.HPType)
                pk.SetHiddenPower(hiddenPower);
            if (details["hyper_train"] is JsonArray hyperTrain && pk is IHyperTrain train)
            {
                train.HT_HP = hyperTrain.Count > 0 && (bool)hyperTrain[0]!;
                train.HT_ATK = hyperTrain.Count > 1 && (bool)hyperTrain[1]!;
                train.HT_DEF = hyperTrain.Count > 2 && (bool)hyperTrain[2]!;
                train.HT_SPA = hyperTrain.Count > 3 && (bool)hyperTrain[3]!;
                train.HT_SPD = hyperTrain.Count > 4 && (bool)hyperTrain[4]!;
                train.HT_SPE = hyperTrain.Count > 5 && (bool)hyperTrain[5]!;
            }
            Permit(pk);
        }

        // A file someone else made, as the player's own catch: their name, IDs and gender as original trainer.
        // An encounter that ties its PID to the trainer (Gen 3/4, a raid seed) is rolled again, keeping the
        // requested shine where the encounter allows it. -> a note when the shine had to change.
        string? Retrain(PKM pk, JsonObject trainer)
        {
            var (shiny, xor, pid) = (pk.IsShiny, (uint)pk.ShinyXor, pk.PID);
            var encounter = new LegalityAnalysis(pk).EncounterOriginal;
            pk.OriginalTrainerTrash.Clear();
            pk.OriginalTrainerName = (string)trainer["ot"]!;
            pk.TID16 = checked((ushort)(int)trainer["tid"]!);
            pk.SID16 = checked((ushort)(int)trainer["sid"]!);
            pk.OriginalTrainerGender = (byte)(int)trainer["gender"]!;
            // An evolved Gen 3 Pokemon's species name over its old one leaves bytes a short OT name makes illegal.
            if (pk is G3PKM && !pk.IsNicknamed && !Accepted(pk, new LegalityAnalysis(pk)))
            {
                pk.NicknameTrash.Clear();
                pk.ClearNickname();
            }
            pk.RefreshChecksum();
            if (pk.IsShiny == shiny && Accepted(pk, new LegalityAnalysis(pk)))
                return null;
            if (pk.IsShiny != shiny && pk.Format >= 7)
            {
                var low = pid & 0xFFFF;
                pk.PID = shiny ? ((uint)(pk.TID16 ^ pk.SID16) ^ low ^ xor) << 16 | low : pid ^ 0x10000000;
                pk.RefreshChecksum();
                if (Accepted(pk, new LegalityAnalysis(pk)))
                    return null;
                pk.PID = pid;
                pk.RefreshChecksum();
            }
            if (Reroll(pk, encounter, shiny))
                return pid == pk.PID ? null : "was rolled again for you: its encounter ties its PID to its IVs and trainer, so those changed";
            if (pk.IsShiny == shiny)
                return null;
            return shiny ? "is no longer shiny: its encounter fixes its PID, and the PID is shiny only for its first trainer"
                         : "is shiny for you: its encounter fixes its PID";
        }

        // An encounter that ties the PID to other values (a Gen 3 method, a Gen 8 seed, a Max Lair catch's OT bytes) is
        // legal or shiny only for the trainer it was rolled for: the encounter rolls again for the new one, keeping
        // nature and gender where it can, and every rolled value is taken. -> true when legal with the shine asked.
        bool Reroll(PKM pk, IEncounterTemplate encounter, bool shiny)
        {
            if (encounter is not IEncounterConvertible convertible || (shiny && encounter.Shiny == Shiny.Never))
                return false;
            var shine = shiny ? Shiny.Always : Shiny.Never;
            var info = new SimpleTrainerInfo(pk.Version)
            {
                OT = pk.OriginalTrainerName, TID16 = pk.TID16, SID16 = pk.SID16,
                Language = pk.Language, Gender = pk.OriginalTrainerGender,
            };
            var kept = pk.Clone();
            Span<int> ivs = stackalloc int[6];
            foreach (var criteria in new[]
                     {
                         EncounterCriteria.Unrestricted with { Shiny = shine, Nature = pk.Nature, Gender = (Gender)pk.Gender },
                         EncounterCriteria.Unrestricted with { Shiny = shine },
                     })
            {
                for (var roll = 0; roll < 8; roll++)
                {
                    var made = convertible.ConvertToPKM(info, criteria);
                    if (made.IsShiny != shiny || made.GetType() != pk.GetType())
                        continue;
                    made.OriginalTrainerTrash.CopyTo(pk.OriginalTrainerTrash);
                    (pk.PID, pk.EncryptionConstant) = (made.PID, made.EncryptionConstant);
                    made.GetIVs(ivs);
                    pk.SetIVs(ivs);
                    (pk.Ability, pk.AbilityNumber, pk.Nature, pk.Gender) = (made.Ability, made.AbilityNumber, made.Nature, made.Gender);
                    if (pk is IScaledSize scaled && made is IScaledSize size)
                        (scaled.HeightScalar, scaled.WeightScalar) = (size.HeightScalar, size.WeightScalar);
                    if (pk is IScaledSize3 scaled3 && made is IScaledSize3 size3)
                        scaled3.Scale = size3.Scale;
                    pk.RefreshChecksum();
                    if (Accepted(pk, new LegalityAnalysis(pk)))
                        return true;
                    kept.Data.CopyTo(pk.Data);
                }
            }
            kept.Data.CopyTo(pk.Data);
            return false;
        }

        // Whether PKHeX takes the record as its own trainer's save keeps it, with handler 0.
        static bool KeepsLegal(PKM pk)
        {
            if (pk.CurrentHandler == 0)
                return true;
            var received = pk.Clone();
            received.CurrentHandler = 0;
            received.RefreshChecksum();
            return new LegalityAnalysis(received).Results.All(r => r.Result != LegalityCheckResultCode.TransferHandlerFlagRequired);
        }

        // A save clears the handler of a Pokemon it receives whose original trainer's name, IDs and gender are its own.
        // A build legal only with a handler (a HOME gift) then goes from another trainer, with the player as handler.
        (PKM, LegalityAnalysis) Handed(PKM pk, ITrainerInfo trainer, LegalityAnalysis la)
        {
            if (!OwnTrainer(pk, trainer) || KeepsLegal(pk))
                return (pk, la);
            var other = pk.Clone();
            Retrain(other, new JsonObject { ["ot"] = "POKELDN", ["tid"] = Random.Shared.Next(0x10000),
                                            ["sid"] = Random.Shared.Next(0x10000), ["gender"] = 0 });
            other.HandlingTrainerTrash.Clear();
            other.HandlingTrainerName = trainer.OT;
            other.HandlingTrainerGender = trainer.Gender;
            other.RefreshChecksum();
            var moved = new LegalityAnalysis(other);
            return Accepted(other, moved) ? (other, moved) : (pk, la);
        }

        static bool OwnTrainer(PKM pk, ITrainerInfo trainer) => pk.OriginalTrainerName == trainer.OT
            && pk.ID32 == trainer.ID32 && pk.OriginalTrainerGender == trainer.Gender;

        JsonObject Check(Game game, byte[] data, JsonObject request)
        {
            var pk = Parse(game, data);
            if (!game.Present(pk.Species, pk.Form))
                throw new InvalidDataException("This species or form is absent from the selected game.");
            if (!pk.ChecksumValid)
                throw new InvalidDataException("The Pokemon checksum is invalid.");
            var maximizePP = false;
            var alphaChanged = false;
            string? note = null;
            void ApplyRibbons(PKM target, JsonObject picks)
            {
                foreach (var (ribbon, count) in picks)
                {
                    var info = Ribbons(target).FirstOrDefault(r => r.Name == ribbon)
                               ?? throw new ArgumentException($"This Pokemon has no ribbon {ribbon}.");
                    SetRibbon(target, info, Math.Clamp((int)count!, 0, RibbonTop(info)));
                }
            }
            if (request["fields"] is JsonObject fields)
                foreach (var (name, value) in fields)
                {
                    switch (name)
                    {
                        case "nickname" when ((string)value!).Trim().Length == 0: pk.ClearNickname(); break;
                        case "nickname": pk.SetNickname((string)value!); break;
                        case "ot_name": pk.OriginalTrainerName = (string)value!; break;
                        case "trainer_id": pk.TID16 = checked((ushort)(int)value!); break;
                        case "secret_id": pk.SID16 = checked((ushort)(int)value!); break;
                        // The bank's editor (docs/gui.md, The bank): what a player can change in the game itself.
                        case "level":
                            var level = (int)value!;
                            if (level < pk.CurrentLevel || level > 100)
                                throw new ArgumentException($"The level goes from {pk.CurrentLevel} to 100: a Pokemon never loses levels.");
                            pk.CurrentLevel = (byte)level;
                            break;
                        case "moves":
                            var moves = ((JsonArray)value!).Select(m => (int)m!).Where(m => m != 0).ToArray();
                            if (moves.Length == 0)
                                throw new ArgumentException("A Pokemon knows at least one move.");
                            if (moves.Any(m => m < 0 || m > pk.MaxMoveID))
                                throw new ArgumentException("One of the moves is not available in this game.");
                            pk.SetMoves(moves.Select(m => (ushort)m).ToArray());
                            pk.HealPP();
                            Permit(pk);
                            break;
                        case "max_pp":
                            maximizePP = (bool)value!;
                            break;
                        case "alpha":
                            if (pk is not IAlpha alpha)
                                throw new ArgumentException("Alpha is not available for this Pokemon.");
                            alpha.IsAlpha = (bool)value!;
                            alphaChanged = true;
                            break;
                        case "held_item":
                            var heldItem = (int)value!;
                            if (heldItem != 0 && (heldItem < 0 || heldItem > pk.MaxItemID ||
                                !ItemRestrictions.IsHeldItemAllowed(heldItem, game.Context)))
                                throw new ArgumentException("This Pokemon cannot hold that item in this game.");
                            pk.HeldItem = heldItem;
                            break;
                        case "ribbons":
                            ApplyRibbons(pk, value!.AsObject());
                            break;
                        // A file someone else made, as the player's own catch: their name, IDs and gender as original trainer.
                        case "trainer":
                            note = Retrain(pk, value!.AsObject());
                            pk.RefreshChecksum();
                            if (!KeepsLegal(pk))
                                throw new ArgumentException("it is legal only with a handler, and your own save clears the handler as it receives it");
                            break;
                        case "mark":
                            var markId = value is JsonValue markValue && markValue.TryGetValue<string>(out var id)
                                ? id : "";
                            var probe = pk.Clone();
                            ApplyMark(probe, markId);
                            probe.RefreshChecksum();
                            var alreadyLegal = Accepted(probe, new LegalityAnalysis(probe));
                            if (markId.Length > 0
                                && fields["options"] is JsonObject markOptions
                                && !alreadyLegal)
                            {
                                // A matchable encounter-roll mark switches the whole record to
                                // another legal wild encounter while keeping the visible choices.
                                var matchRequest = new JsonObject
                                {
                                    ["data"] = Convert.ToBase64String(data),
                                    ["mark"] = markId,
                                };
                                var matched = MatchMark(game, matchRequest);
                                var replacement = Parse(game, Convert.FromBase64String((string)matched["data"]!));
                                var kept = Wish.From(markOptions);
                                var preserved = false;
                                // Try to keep the visible choices; if the matched encounter cannot
                                // carry them (Sword/Shield's seed-correlated IVs), keep the legal
                                // matched record instead and show its actual values.
                                var applied = replacement.Clone();
                                kept.Apply(applied);
                                ApplyDetails(applied, kept.Details);
                                if (markOptions["ribbons"] is JsonObject keptRibbons)
                                    ApplyRibbons(applied, keptRibbons);
                                applied.ResetPartyStats();
                                applied.RefreshChecksum();
                                if (Accepted(applied, new LegalityAnalysis(applied)))
                                {
                                    replacement = applied;
                                    preserved = true;
                                }
                                ApplyMark(replacement, markId);
                                replacement.ResetPartyStats();
                                replacement.RefreshChecksum();
                                var matchedReply = Describe(game, replacement, new LegalityAnalysis(replacement), details: true);
                                matchedReply["battle"] = Battle(replacement);
                                var replyOptions = SourceOptions(replacement, game);
                                if (preserved && markOptions["ribbons"] is JsonObject ribbons)
                                    replyOptions["ribbons"] = ribbons.DeepClone();
                                matchedReply["options"] = replyOptions;
                                return matchedReply;
                            }
                            ApplyMark(pk, markId);
                            break;
                        case "details":
                            break; // applied below, after the ordinary option fields
                        case "options":
                            break; // read by the mark branch; the ordinary fields carry the edits
                        default: throw new ArgumentException($"Unsupported edit {name}.");
                    }
                }
            if (request["fields"] is JsonObject fieldsWithDetails
                && fieldsWithDetails["details"] is JsonObject details)
                ApplyDetails(pk, details);
            if (maximizePP)
            {
                if (pk.IsEgg || !Legal.IsPPUpAvailable(pk))
                    throw new ArgumentException("PP Ups are not available for this Pokemon.");
                pk.SetMaximumPPUps();
            }
            if (alphaChanged && pk is IPlusRecord)
                Permit(pk);
            pk.RefreshChecksum();
            var repaired = (bool?)request["repair"] == true
                ? RepairNames(pk, new LegalityAnalysis(pk)) : [];
            if ((bool?)request["fresh"] == true && pk is IHomeTrack { HasTracker: true })
            {
                note = "kept its original PID and encryption constant because it has a HOME tracker";
            }
            else if ((bool?)request["fresh"] == true)
            {
                var (pid, ec) = (pk.PID, pk.EncryptionConstant);
                var legal = Accepted(pk, new LegalityAnalysis(pk));
                var xor = (pk.PID >> 16) ^ (pk.PID & 0xFFFF);
                var high = (uint)Random.Shared.Next(0x10000);
                pk.PID = (high << 16) | (high ^ xor);
                pk.EncryptionConstant = (uint)Random.Shared.NextInt64(1, 1L << 32);
                // Some encounters tie their PID or encryption constant to other fields.
                if (legal && !Accepted(pk, new LegalityAnalysis(pk)))
                {
                    (pk.PID, pk.EncryptionConstant) = (pid, ec);
                    note = "kept its original PID and encryption constant to preserve encounter legality";
                }
            }
            pk.ResetPartyStats();
            pk.RefreshChecksum();
            // A box record carries no party stats; the receiving console computes them, so do the same.
            if (pk is PB7 pb7)
            {
                pb7.ResetPartyStats();
                ResetSizes(pb7);
            }
            var reply = Describe(game, pk, new LegalityAnalysis(pk), details: true);
            if (note is not null)
                reply["note"] = note;
            if (repaired.Count > 0)
                reply["repaired"] = repaired;
            reply["battle"] = Battle(pk);
            return reply;
        }

        // A banked Pokemon taken to `game` through PKHeX's HOME conversion (docs/gui.md, The bank). A Pokemon from
        // another game carries the bank's HOME tracker under the "made" setting [HomeTrackerUtil].
        (PKM? Pokemon, LegalityAnalysis? Legality, string Refusal) Moved(Game from, Game to, byte[] data, ulong tracker,
                                                                           ITrainerInfo owner)
            // Between two Gen 3 games (FireRed and Emerald) a Pokemon moves by trade, not through HOME.
            => Converted(Parse(from, data), to, tracker, owner, from.Context != to.Context);

        (PKM? Pokemon, LegalityAnalysis? Legality, string Refusal) Converted(PKM source, Game to, ulong tracker,
                                                                               ITrainerInfo owner, bool transfer)
        {
            if (!source.ChecksumValid)
                return (null, null, "The Pokemon checksum is invalid.");
            PKM pk = source;
            if (transfer)
            {
                // Let's Go's format (7) is above FireRed's, so the converter alone would let a PK3 through.
                if (to.Context == EntityContext.Gen7b || !EntityConverter.IsConvertibleToFormat(source, to.Blank().Format))
                    return (null, null, "HOME cannot send Pokemon into this game.");
                if (source.IsEgg)
                    return (null, null, "An egg stays in its own game.");
                // HOME's screen for FireRed and LeafGreen: no held item, no hidden move (HM).
                if (source is PK3 && source.HeldItem != 0)
                    return (null, null, "HOME takes a FireRed or LeafGreen Pokemon only without a held item.");
                if (source is PK3 && source.Moves.Any(m => hiddenMoves.Contains(m)))
                    return (null, null, "HOME takes a FireRed or LeafGreen Pokemon only without an HM move.");
                if (!to.Present(source.Species, source.Form))
                    return (null, null, source.Form == 0 ? $"{strings.specieslist[source.Species]} is not in that game."
                                                         : $"This form of {strings.specieslist[source.Species]} is not in that game.");
                pk = EntityConverter.ConvertToType(source, to.Blank().GetType(), out var result)
                     ?? throw new InvalidDataException($"PKHeX has no transfer route ({result}).");
                if (!emptyTracker && pk is IHomeTrack { HasTracker: false } home)
                    home.Tracker = MadeTracker(tracker);
                // The bank's owner receives it in the new game, as HOME hands it to the save it is moved into.
                if (pk is IHandlerUpdate handler)
                    handler.UpdateHandler(owner);
                else if (pk is PB8 pb8)
                    pb8.UpdateHandler(owner);
                pk.ResetPartyStats();
                pk.RefreshChecksum();
            }
            else if (pk is PB7 pb7)
            {
                // Older received files could carry a zero-padded or stale party tail. CP, height
                // and weight are derived values, so recalculate them as the game does.
                pb7.ResetPartyStats();
                ResetSizes(pb7);
                pb7.RefreshChecksum();
            }
            var la = new LegalityAnalysis(pk);
            // Sword/Shield's check wants a Pokemon from another game handled even by its own trainer.
            if (!Accepted(pk, la) && transfer && pk.CurrentHandler == 0)
            {
                pk.CurrentHandler = 1;
                pk.HandlingTrainerName = owner.OT;
                pk.HandlingTrainerGender = owner.Gender;
                if (pk is IHandlerLanguage language)
                    language.HandlingTrainerLanguage = (byte)owner.Language;
                pk.RefreshChecksum();
                var handled = new LegalityAnalysis(pk);
                if (Accepted(pk, handled))
                    la = handled;
                else
                    pk.CurrentHandler = 0;
            }
            // A move the new game lacks: HOME's games replace the moves, so the bank takes PKHeX's suggestion.
            if (!Accepted(pk, la) && transfer && la.Info.Moves.Any(m => !m.Valid))
            {
                Refit(pk, Wish.From(null));
                pk.RefreshChecksum();
                la = new LegalityAnalysis(pk);
            }
            if (!Accepted(pk, la))
            {
                var repaired = RepairNames(pk, la);
                if (repaired.Count > 0)
                    la = new LegalityAnalysis(pk);
            }
            return Accepted(pk, la) || allowIllegal ? (pk, la, "") : (pk, la, Plain(la));
        }

        // A Pokemon file or a game save, each Pokemon in it as the bank would keep it (docs/gui.md, Importing). A
        // record of a game the bank holds stays as it is; any other goes through HOME's conversion.
        JsonObject Import(JsonObject request)
        {
            var data = Convert.FromBase64String((string)request["data"]!);
            var name = (string?)request["name"] ?? "";
            var found = new JsonArray();
            var reply = new JsonObject { ["pokemon"] = found };
            if (PksmBank.Read(data) is { } pksm)
            {
                reply["save"] = $"PKSM bank, {pksm.Boxes} boxes";
                foreach (var (box, slot, pk) in pksm.Pokemon)
                    found.Add((JsonNode?)Imported(request, pk, $"Box {box + 1}, slot {slot + 1}"));
            }
            else if (SaveUtil.TryGetSaveFile(data, out var sav, name))
            {
                // A GBA save does not say which of its pair it is; PKHeX guesses FireRed or Ruby.
                var version = sav switch
                {
                    SAV3FRLG => "FireRed/LeafGreen",
                    SAV3RS => "Ruby/Sapphire",
                    _ => GameInfo.GetVersionName(sav.Version),
                };
                reply["save"] = $"{version}, {sav.OT}";
                if (sav.HasParty)
                    for (var slot = 0; slot < sav.PartyCount; slot++)
                        if (sav.GetPartySlotAtIndex(slot) is { Species: not 0 } pk)
                            found.Add((JsonNode?)Imported(request, pk, $"Party, slot {slot + 1}"));
                if (sav.HasBox)
                    for (var box = 0; box < sav.BoxCount; box++)
                    {
                        var title = sav is IBoxDetailNameRead named && named.GetBoxName(box) is { Length: > 0 } n
                            ? n : $"Box {box + 1}";
                        for (var slot = 0; slot < sav.BoxSlotCount; slot++)
                            if (sav.GetBoxSlotAtIndex(box, slot) is { Species: not 0 } pk)
                                found.Add((JsonNode?)Imported(request, pk, $"{title}, slot {slot + 1}"));
                    }
            }
            else if (FileUtil.TryGetPKM(data, out var pk, Path.GetExtension(name)))
                found.Add((JsonNode?)Imported(request, pk, ""));
            else
                throw new InvalidDataException("PKHeX reads neither a Pokemon nor a game save in this file.");
            return reply;
        }

        // `key` names the record as it sits in the file, so the app imports each one once.
        JsonObject Imported(JsonObject request, PKM source, string where)
        {
            var stored = new byte[source.SIZE_STORED];
            source.WriteDecryptedDataStored(stored);
            JsonObject reply;
            try
            {
                var (game, pk, la, notes) = Banked(request, source.Clone());
                reply = Describe(games[game], pk, la);
                reply["game"] = game;
                reply["notes"] = notes;
            }
            catch (InvalidDataException e)
            {
                reply = new JsonObject
                {
                    ["species"] = source.Species < strings.specieslist.Length ? strings.specieslist[source.Species] : "",
                    ["species_id"] = source.Species,
                    ["shiny"] = source.IsShiny,
                    ["refusal"] = e.Message,
                };
            }
            reply["key"] = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(stored));
            reply["where"] = where;
            reply["source"] = source.GetType().Name;
            return reply;
        }

        (string Game, PKM Pokemon, LegalityAnalysis Legality, JsonArray Notes) Banked(JsonObject request, PKM source)
        {
            if (!source.ChecksumValid)
                throw new InvalidDataException("The Pokemon checksum is invalid.");
            source.ResetPartyStats();
            if (source is PB7 pb7)
                ResetSizes(pb7);
            source.RefreshChecksum();
            foreach (var (key, game) in games)
                if (source.GetType() == game.Blank().GetType())
                {
                    var la = new LegalityAnalysis(source);
                    var repaired = allowIllegal ? new JsonArray() : RepairNames(source, la);
                    if (repaired.Count > 0)
                        la = new LegalityAnalysis(source);
                    return Accepted(source, la) || allowIllegal ? (key, source, la, repaired)
                        : throw new InvalidDataException(Plain(la));
                }
            // What HOME's way in takes off: the held item goes back to the bag, and Pal Park and Poke Transfer
            // refuse a Pokemon knowing an HM. The file is left as it is, so the item and moves stay in that game.
            var notes = new JsonArray();
            if (source.HeldItem != 0)
            {
                var items = strings.GetItemStrings(source.Context, source.Version);
                notes.Add((JsonNode?)$"Left its {(source.HeldItem < items.Length ? items[source.HeldItem] : $"item {source.HeldItem}")} behind");
                source.HeldItem = 0;
            }
            var hidden = source.Format switch { 3 => hiddenMoves, 4 => hiddenMoves4, _ => [] };
            if (source.Moves.Where(hidden.Contains).ToArray() is { Length: > 0 } forgotten)
            {
                source.SetMoves(source.Moves.Where(m => m != 0 && !hidden.Contains(m)).ToArray());
                source.FixMoves();
                notes.Add((JsonNode?)$"Forgot {string.Join(", ", forgotten.Select(m => strings.movelist[m]))}");
            }
            source.RefreshChecksum();
            // HOME's games replace moves a game lacks; a move its own game never allowed is no such move.
            if (!allowIllegal && new LegalityAnalysis(source) is { Valid: false } own)
                throw new InvalidDataException(Plain(own));
            var refusals = new List<string>();
            var trainers = request["trainers"] as JsonObject;
            foreach (var key in new[] { "frlg", "sv", "swsh", "bdsp", "pla", "za" })
            {
                var tracker = (ulong)Random.Shared.NextInt64(1, long.MaxValue);
                if (trainers?[key] is not JsonObject trainer)
                {
                    refusals.Add($"{key} has no trainer settings.");
                    continue;
                }
                var owner = Trainer(games[key], new JsonObject { ["trainer"] = trainer.DeepClone() }).Item2;
                var (pk, la, refusal) = Converted(source.Clone(), games[key], tracker, owner, true);
                if (pk is null || la is null || refusal.Length > 0)
                {
                    refusals.Add(refusal.Split('\n')[0]);
                    continue;
                }
                if (!pk.Moves.SequenceEqual(source.Moves))
                    notes.Add((JsonNode?)"New moves for its new game");
                return (key, pk, la, notes);
            }
            // A game HOME cannot reach or without the species says least; PKHeX's own reason says most.
            throw new InvalidDataException(
                refusals.FirstOrDefault(r => !r.StartsWith("HOME cannot send") && !r.EndsWith("not in that game."))
                ?? (refusals.Any(r => r.EndsWith("not in that game."))
                    ? $"{strings.specieslist[source.Species]} is in no game HOME can send it to."
                    : "HOME cannot send it into a game the bank holds."));
        }

        ulong Tracker(JsonObject request) => ulong.Parse((string?)request["tracker"] ?? "0");

        // A Max Raid boss as a den holds it before a catch: one seed of a base den encounter of the boss's species, form
        // and Gigantamax state gives its encryption constant, trainer id, raw PID, IVs, ability, gender, nature, size, level
        // and Dynamax level [EncounterStatic8N, RaidRNG] (docs/swsh_raid.md, A boss a catch keeps legal).
        JsonObject RaidBoss(Game game, JsonObject request)
        {
            var source = (PK8)Parse(game, Convert.FromBase64String((string)request["data"]!));
            var wanted = (int)request["rank"]!;
            var shiny = (bool?)request["shiny"] ?? source.IsShiny;
            var blank = new PK8 { Species = source.Species, Form = source.Form };
            List<EncounterStatic8N> dens = [];
            try
            {
                EncounterMovesetGenerator.PriorityList = [EncounterTypeGroup.Static];
                foreach (var version in (GameVersion[])[GameVersion.SW, GameVersion.SH])
                    dens.AddRange(EncounterMovesetGenerator.GenerateEncounters(blank, new SimpleTrainerInfo(version), ReadOnlyMemory<ushort>.Empty, version)
                        .OfType<EncounterStatic8N>()
                        .Where(e => e.Species == source.Species && e.Form == source.Form && e.CanGigantamax == source.CanGigantamax));
            }
            finally
            {
                EncounterMovesetGenerator.ResetFilters();
            }
            if (dens.Count == 0)
                throw new ArgumentException("No Max Raid den holds this Pokemon in this form and Gigantamax state.");
            // A rank's levels are 15 + 10 rank to 20 + 10 rank; a den gives its nearest rank for one it does not hold.
            static int RankOf(EncounterStatic8N den, int rank) => Math.Clamp(rank, (den.LevelMin - 15) / 10, (den.LevelMax - 20) / 10);
            var den = dens.MinBy(e => Math.Abs(RankOf(e, wanted) - wanted))!;
            var rank = RankOf(den, wanted);

            var rand = new Xoroshiro128Plus(Util.Rand.Rand64());
            PK8? best = null;
            ulong bestSeed = 0;
            int bestScore = -1;
            for (int i = 0; i < 4_000_000 && bestScore < 3; i++)
            {
                var seed = rand.Next();
                var draw = new Xoroshiro128Plus(seed);
                draw.NextInt();
                var fake = (uint)draw.NextInt();
                if (ShinyUtil.GetShinyXor((uint)draw.NextInt(), fake) < 16 != shiny)
                    continue;
                // The level and Dynamax level come from the seed's own first draws [EncounterStatic8N.FinishCorrelation].
                var levels = new Xoroshiro128Plus(seed);
                var level = (byte)(15 + 10 * rank + (int)levels.NextInt(6));
                var dynamax = (byte)(rank == 4 ? 6 + (int)levels.NextInt(3) : rank + 1 + (int)levels.NextInt(2));
                var pk = new PK8
                {
                    Species = source.Species, Form = source.Form, ID32 = fake, MetLevel = level, CurrentLevel = level,
                    DynamaxLevel = dynamax, CanGigantamax = source.CanGigantamax,
                };
                den.GenerateSeed64(pk, new SimpleTrainerInfo(GameVersion.SW), seed);
                if (!den.IsPossibleSeed(pk, seed, true).Possible)
                    continue;
                var score = (pk.Nature == source.Nature ? 2 : 0) + (pk.Gender == source.Gender ? 1 : 0);
                if (score > bestScore)
                    (best, bestSeed, bestScore) = (pk, seed, score);
            }
            if (best is null)
                throw new ArgumentException("No den seed gives this boss.");
            best.SetMoves(source.Moves);
            // A den's level is below a boss built past it: a move learned between the two makes the catch illegal.
            if (new LegalityAnalysis(best).Info.Moves.Any(m => !m.Valid))
            {
                var top = new ushort[4];
                GameData.GetLearnSource(GameVersion.SW).GetLearnset(best.Species, best.Form).SetEncounterMoves(best.CurrentLevel, top);
                best.SetMoves(top);
            }
            best.HealPP();
            best.ResetPartyStats();
            return new JsonObject
            {
                ["data"] = Convert.ToBase64String(game.Write(best)),
                ["seed"] = bestSeed.ToString("x16"),
                ["rank"] = rank,
                ["den"] = den.Name,
            };
        }

        JsonObject Move(Game game, JsonObject request)
        {
            var from = games[(string)request["source"]!];
            var (pk, la, refusal) = Moved(from, game, Convert.FromBase64String((string)request["data"]!), Tracker(request),
                                          Trainer(game, request).Item2);
            if (pk is null || la is null || refusal.Length > 0)
                throw new InvalidDataException(refusal);
            return Describe(game, pk, la, details: true);
        }

        // Every game the banked Pokemon could go to, `game` being the one it is in now.
        JsonObject Destinations(Game game, JsonObject request)
        {
            var data = Convert.FromBase64String((string)request["data"]!);
            var tracker = Tracker(request);
            var reply = new JsonObject();
            foreach (var (key, to) in games)
            {
                string refusal, state = "";
                try
                {
                    var (pk, la, why) = Moved(game, to, data, tracker, Trainer(to, request).Item2);
                    refusal = why;
                    if (pk is not null && la is not null)
                        state = TrackerState(pk, la);
                }
                catch (Exception e)
                {
                    refusal = e.Message;
                }
                reply[key] = new JsonObject { ["ok"] = refusal.Length == 0, ["reason"] = refusal, ["home_tracker"] = state };
            }
            return new JsonObject { ["games"] = reply };
        }

        // A Showdown or Smogon set, read by PKHeX's own parser in any language it knows, as the values `make` takes.
        // A line it cannot read or a choice this game lacks is an error; a value the builder does not set is a note.
        JsonObject Paste(Game game, JsonObject request)
        {
            var (_, trainer) = Trainer(game, request);
            // The parser reads item names and forms in the context of the most recent trainer.
            RecentTrainerCache.SetRecentTrainer(trainer);
            var lines = ((string)request["text"]!).Replace("\r", "").Split('\n');
            var sets = new JsonArray();
            var blank = game.Blank();
            var dummied = MoveInfo.GetDummiedMovesHashSet(game.Context);
            var errorText = BattleTemplateParseErrorLocalization.Get(displayLanguage);
            // Whether a line holds the token in any language the parser reads (French writes "IVs : 0 Atq").
            static bool Names(string line, BattleTemplateToken token) => BattleTemplateLocalization.GetAll().Values
                .Any(l => l.Config.TryParse(line.Trim(), out _) == token);
            // A set is a run of lines between blank ones, as PKHeX's parser splits them.
            var blocks = new List<List<string>> { new() };
            foreach (var line in lines)
                if (!string.IsNullOrWhiteSpace(line))
                    blocks[^1].Add(line);
                else if (blocks[^1].Count > 0)
                    blocks.Add([]);
            foreach (var block in blocks.Where(b => b.Count > 0))
            {
                var set = ShowdownParsing.GetShowdownSets(block).Single();
                var errors = new JsonArray();
                var notes = new JsonArray();
                foreach (var invalid in set.InvalidLines)
                    errors.Add((JsonNode?)invalid.Humanize(errorText));
                var species = set.Species;
                var name = species < strings.specieslist.Length ? strings.specieslist[species] : "";
                // A team export opens with a "=== [gen9] Team ===" line, read as a set with nothing in it.
                if (species == 0 && set.InvalidLines.Count == 0)
                    continue;
                if (species == 0)
                {
                    errors.Add((JsonNode?)"The first line names no Pokemon.");
                    sets.Add((JsonNode?)new JsonObject { ["errors"] = errors });
                    continue;
                }
                // A set that names no form takes the game's own: "Zorua" in Legends Arceus is the Hisuian one.
                var form = set.Form == 0 && set.FormName.Length == 0 ? FirstForm(game, species) ?? 0 : set.Form;
                // Gen 3 PK3 has no form byte for Deoxys; its form follows the cartridge (FR/LG/E/RS).
                if (game.Context == EntityContext.Gen3 && species == (ushort)PKHeX.Core.Species.Deoxys && form <= 3)
                    form = 0;
                if (!game.Present(species, form))
                {
                    errors.Add((JsonNode?)(FirstForm(game, species) is not null
                        ? $"{name} has no {set.FormName} form in this game."
                        : $"{name} is not in this game."));
                    sets.Add((JsonNode?)new JsonObject { ["species"] = name, ["errors"] = errors });
                    continue;
                }
                var detail = game.Table.GetFormEntry(species, form);
                var options = new JsonObject();
                if (form != 0)
                    options["form"] = form;
                if (set.Nature != Nature.Random)
                    options["nature"] = (int)set.Nature;
                if (set.Ability >= 0)
                {
                    if (game.Context == EntityContext.Gen9a)
                        notes.Add((JsonNode?)"Legends Z-A has no abilities; the ability was left out.");
                    else if (Enumerable.Range(0, detail.AbilityCount).All(i => detail.GetAbilityAtIndex(i) != set.Ability))
                        errors.Add((JsonNode?)$"{name} cannot have {strings.abilitylist[set.Ability]}.");
                    else
                        options["ability"] = set.Ability;
                }
                if (set.Gender is { } gender && !detail.Genderless && !detail.OnlyFemale && !detail.OnlyMale)
                    options["gender"] = (int)gender;
                if (set.HeldItem != 0)
                {
                    if (!ItemRestrictions.IsHeldItemAllowed(set.HeldItem, game.Context))
                        errors.Add((JsonNode?)$"{strings.GetItemStrings(game.Context, game.Versions[0])[set.HeldItem]} cannot be held in this game.");
                    else
                        options["held_item"] = set.HeldItem;
                }
                var moves = new JsonArray();
                var moveNames = new JsonArray();
                foreach (var move in set.Moves)
                {
                    if (move == 0)
                        continue;
                    if (move > blank.MaxMoveID || MoveInfo.IsDummiedMove(dummied, move))
                        errors.Add((JsonNode?)$"{strings.movelist[move]} is not in this game.");
                    else
                    {
                        moves.Add((JsonNode?)move);
                        moveNames.Add((JsonNode?)strings.movelist[move]);
                    }
                }
                if (moves.Count > 0)
                    options["moves"] = moves;
                // The parser keeps stats in PKHeX's order, Speed fourth (H/A/B/S/C/D).
                string[] stats = ["hp", "atk", "def", "spe", "spa", "spd"];
                // The parser fills an absent IVs line with 31s, which most wild catches cannot carry; a set names IVs to ask for them.
                if (block.Any(line => Names(line, BattleTemplateToken.IVs)))
                    options["ivs"] = new JsonObject(stats.Select((s, i) => KeyValuePair.Create(s, (JsonNode?)set.IVs[i])));
                if (set.EVs.Any(v => v != 0))
                {
                    if (blank is IAwakened or IGanbaru)
                        notes.Add((JsonNode?)"This game has no EVs; the EVs were left out.");
                    else if (set.EVs.Sum() > EffortValues.Max510)
                        errors.Add((JsonNode?)$"EVs add up to {set.EVs.Sum()}; at most {EffortValues.Max510}.");
                    else
                        options["effort"] = new JsonObject(stats.Select((s, i) => KeyValuePair.Create(s, (JsonNode?)Math.Min(set.EVs[i], EffortValues.Max252))));
                }
                if (set.TeraType != MoveType.Any)
                {
                    if (game.Context != EntityContext.Gen9)
                        notes.Add((JsonNode?)"The Tera Type is not available in this game.");
                    else if (!TeraTypeUtil.IsOverrideValid((byte)set.TeraType))
                        errors.Add((JsonNode?)$"{set.TeraType} is not a valid Tera Type.");
                    else
                        options["tera"] = (int)set.TeraType;
                }
                if (set.CanGigantamax || set.DynamaxLevel != 10)
                    notes.Add((JsonNode?)"Gigantamax and Dynamax level are not set.");
                if (set.HiddenPowerType >= 0 && blank.Format < 8)
                    notes.Add((JsonNode?)"Hidden Power follows the IVs; its type is not set.");
                // Showdown leaves out a friendship of 255, its default; a set asks for one only by naming it, so an
                // event Pokemon whose friendship is fixed still builds from a set that does not.
                if (block.Any(line => Names(line, BattleTemplateToken.Friendship)))
                    options["friendship"] = set.Friendship;
                sets.Add((JsonNode?)new JsonObject
                {
                    ["species"] = name,
                    ["species_id"] = species,
                    ["form"] = form == 0 ? "" : ShowdownParsing.GetStringFromForm(form, strings, species, game.Context),
                    ["nickname"] = set.Nickname,
                    ["level"] = set.Level,
                    ["shiny"] = set.Shiny,
                    ["options"] = options,
                    ["moves"] = moveNames,
                    ["errors"] = errors,
                    ["notes"] = notes,
                });
            }
            if (sets.Count == 0)
                throw new ArgumentException("The text holds no Pokemon set.");
            return new JsonObject { ["sets"] = sets };
        }

        // PKHeX's Gen 3 event table (internal, read by name: pin the package before renaming it; the attribute keeps
        // it through trimming). Japanese distributions are left out: their names do not render on a European cartridge.
        [DynamicDependency(DynamicallyAccessedMemberTypes.PublicFields | DynamicallyAccessedMemberTypes.NonPublicFields,
            "PKHeX.Core.EncountersWC3", "PKHeX.Core")]
        IEnumerable<EncounterGift3> Gen3Events() =>
            ((EncounterGift3[])typeof(PK3).Assembly.GetType("PKHeX.Core.EncountersWC3")!
                .GetField("Encounter_WC3", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static)!
                .GetValue(null)!).Where(e => !e.IsEgg && e.Language != (byte)LanguageID.Japanese);

        // Colosseum, Japanese Colosseum Bonus Disc and XD gifts that transfer to GBA as PK3, found by species so a
        // PKHeX update that reorders a table fails instead of handing out another Pokemon. Language 0 follows the request.
        [DynamicDependency(DynamicallyAccessedMemberTypes.PublicFields | DynamicallyAccessedMemberTypes.NonPublicFields,
            "PKHeX.Core.Encounters3RSE", "PKHeX.Core")]
        [DynamicDependency(DynamicallyAccessedMemberTypes.PublicFields | DynamicallyAccessedMemberTypes.NonPublicFields,
            "PKHeX.Core.Encounters3Colo", "PKHeX.Core")]
        [DynamicDependency(DynamicallyAccessedMemberTypes.PublicFields | DynamicallyAccessedMemberTypes.NonPublicFields,
            "PKHeX.Core.Encounters3XD", "PKHeX.Core")]
        IEnumerable<(string Name, IEncounterConvertible Encounter, int FixedLanguage, ushort Tid)> GameCubeGen3Events()
        {
            var asm = typeof(PK3).Assembly;
            const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
            IEncounterConvertible[] Table(string type, string field) =>
                (IEncounterConvertible[])asm.GetType($"PKHeX.Core.{type}")!.GetField(field, flags)!.GetValue(null)!;
            IEncounterConvertible Pick(IEncounterConvertible[] table, ushort species) =>
                table.FirstOrDefault(e => ((IEncounterable)e).Species == species)
                ?? throw new InvalidDataException($"PKHeX's GameCube gift table has no species {species}.");
            var coloR = Table("Encounters3RSE", "ColoGiftsR");
            var coloS = Table("Encounters3RSE", "ColoGiftsS");
            var colo = Table("Encounters3Colo", "Gifts");
            var xd = Table("Encounters3XD", "Gifts");
            var xdShadow = Table("Encounters3XD", "Shadow");
            return
            [
                ("MATTLE Ho-Oh", Pick(coloS, 250), 0, 10048),
                ("DUKING Plusle", Pick(colo, 311), 0, 37149),
                ("Colosseum Pikachu", Pick(coloR, 25), (int)LanguageID.Japanese, 31121),
                ("AGETO Celebi", Pick(coloR, 251), (int)LanguageID.Japanese, 31121),
                ("XD Eevee", Pick(xd, 133), 0, 0),
                ("XD Chikorita", Pick(xd, 152), 0, 0),
                ("XD Cyndaquil", Pick(xd, 155), 0, 0),
                ("XD Totodile", Pick(xd, 158), 0, 0),
                ("XD Lugia", Pick(xdShadow, 249), 0, 0),
            ];
        }

        string EventName(EncounterGift3 e) => $"{e.OriginalTrainerName} {strings.specieslist[e.Species]}";

        JsonObject Events()
        {
            var list = new JsonArray();
            foreach (var e in Gen3Events())
                list.Add((JsonNode?)new JsonObject
                {
                    ["name"] = EventName(e), ["species"] = e.Species, ["level"] = e.Level,
                    ["language"] = e.Language, ["trainer_id"] = e.TID16,
                });
            foreach (var e in GameCubeGen3Events())
                list.Add((JsonNode?)new JsonObject
                {
                    ["name"] = e.Name, ["species"] = ((IEncounterable)e.Encounter).Species,
                    ["level"] = ((IEncounterable)e.Encounter).LevelMin,
                    ["language"] = e.FixedLanguage, ["trainer_id"] = e.Tid,
                });
            return new JsonObject { ["events"] = list };
        }

        // A fresh copy of one event, made by PKHeX's own PID/IV method for it. `language` picks among the
        // event's language releases (0 takes any); an event released in every language takes it too.
        JsonObject Event(Game game, JsonObject request)
        {
            if (game.Context != EntityContext.Gen3)
                throw new ArgumentException("Gen 3 events are only available for FireRed/LeafGreen.");
            var name = (string)request["name"]!;
            var language = (int?)request["language"] ?? 0;
            IEncounterConvertible encounter;
            ITrainerInfo trainer;
            var matches = Gen3Events().Where(e => EventName(e) == name).ToList();
            if (matches.Count > 0)
            {
                encounter = matches.FirstOrDefault(e => e.Language == language)
                            ?? matches.FirstOrDefault(e => e.Language == (byte)LanguageID.English) ?? matches[0];
                trainer = new SimpleTrainerInfo(GameVersion.FR)
                {
                    Language = language is > 0 and <= 7 ? language : (int)LanguageID.English,
                };
            }
            else if (GameCubeGen3Events().FirstOrDefault(e => e.Name == name) is { Encounter: not null } gift)
            {
                encounter = gift.Encounter;
                var useLang = gift.FixedLanguage != 0 ? gift.FixedLanguage
                              : language is > 0 and <= 7 ? language : (int)LanguageID.English;
                // A Japanese XD's TID/SID pair follows its name screen's ball roll; PKHeX refuses one no seed reaches.
                ushort tid, sid;
                do
                {
                    var xdSeed = XDRNG.Next((uint)Random.Shared.NextInt64(0, 1L << 32));
                    (tid, sid) = ((ushort)(xdSeed >> 16), (ushort)(XDRNG.Next(xdSeed) >> 16));
                } while (!MethodCXD.TryGetSeedTrainerID(tid, sid, out _));
                trainer = new SimpleTrainerInfo(GameVersion.E)
                {
                    OT = useLang == (int)LanguageID.Japanese ? "ミハエル" : "MICHAEL",
                    TID16 = tid,
                    SID16 = sid,
                    Language = useLang,
                };
            }
            else
                throw new ArgumentException($"No Gen 3 event is named {name}.");
            // A random roll can land on a PID its own check rejects (seen on 10 ANIV Entei): roll again.
            PKM pk = null!;
            LegalityAnalysis la = null!;
            var berrySeed = Random.Shared.Next(0x100);
            var limit = encounter is EncounterGift3 { Method: PIDType.BACD_RBCD } ? 256 : 32;
            for (var attempt = 0; attempt < limit; attempt++)
            {
                pk = encounter.ConvertToPKM(trainer, EncounterCriteria.Unrestricted);
                if (pk is CK3 ck)
                    pk = ck.ConvertToPK3();
                else if (pk is XK3 xk)
                    pk = xk.ConvertToPK3();
                // PKHeX's Berry Glitch Fix generator picks RUBY's fixed seed for SAPHIRE too; scan all 8-bit seeds.
                if (attempt > 0 && encounter is EncounterGift3 { Method: PIDType.BACD_RBCD } berry)
                    berry.GenerateSeed32(pk, (uint)((berrySeed + attempt) & 0xFF));
                pk.ResetPartyStats();
                pk.RefreshChecksum();
                la = new LegalityAnalysis(pk);
                if (la.Valid)
                    break;
            }
            if (!la.Valid)
                throw new InvalidDataException($"PKHeX made an illegal {name}: {la.Report(displayLanguage)}");
            return new JsonObject
            {
                ["data"] = Convert.ToBase64String(game.Write(pk)),
                ["name"] = name, ["language"] = pk.Language,
                ["summary"] = $"{strings.specieslist[pk.Species]} Lv{pk.CurrentLevel} {strings.natures[(int)pk.Nature]}, "
                              + $"OT {pk.OriginalTrainerName} {pk.TID16:00000}, PID {pk.PID:X8}",
            };
        }

        // A game's Mystery Gift Pokemon in PKHeX's own event database, eggs left out, each under a key that names it
        // across PKHeX updates: its card, species, form and Tera type (one Mew card holds eighteen, one per type). Two
        // records under one key differ only in what the Pokemon does not carry, such as the card's revision.
        IEnumerable<(string Key, MysteryGift Gift)> GiftEvents(Game game)
        {
            MysteryGift[] table = game.Context switch
            {
                EntityContext.Gen7b => EncounterEvent.MGDB_G7GG,
                EntityContext.Gen8 => EncounterEvent.MGDB_G8,
                EntityContext.Gen8a => EncounterEvent.MGDB_G8A,
                EntityContext.Gen8b => EncounterEvent.MGDB_G8B,
                EntityContext.Gen9 => EncounterEvent.MGDB_G9,
                EntityContext.Gen9a => EncounterEvent.MGDB_G9A,
                _ => throw new ArgumentException("PKHeX has no Mystery Gift Pokemon for this game."),
            };
            var seen = new HashSet<string>();
            foreach (var gift in table.Where(g => g.IsEntity && !g.IsEgg))
            {
                var key = $"{gift.CardID:0000}-{gift.Species}-{gift.Form}"
                          + (gift is ITeraTypeReadOnly tera ? $"-{(int)tera.TeraType}" : "");
                if (seen.Add(key))
                    yield return (key, gift);
            }
        }

        static string GiftKey(MysteryGift gift) => $"{gift.CardID:0000}-{gift.Species}-{gift.Form}"
                                                   + (gift is ITeraTypeReadOnly tera ? $"-{(int)tera.TeraType}" : "");

        // The day a card's distribution opened, where PKHeX holds it or GiftDates does.
        static DateOnly? GiftDate(MysteryGift gift)
        {
            var window = default(DistributionWindow);
            var known = gift switch
            {
                WB7 g => EncounterServerDate.GetDistributionWindow(g, out window),
                WC8 g => EncounterServerDate.GetDistributionWindow(g, out window),
                WA8 g => EncounterServerDate.GetDistributionWindow(g, out window),
                WB8 g => EncounterServerDate.GetDistributionWindow(g, out window),
                WC9 g => EncounterServerDate.GetDistributionWindow(g, out window),
                WA9 g => EncounterServerDate.GetDistributionWindow(g, out window),
                _ => false,
            };
            if (known && window.Start.Year > 1)
                return window.Start;
            return GiftDates.Opened(gift, GiftKey(gift));
        }

        // The game's Mystery Gift Pokemon, newest first, each made as the request's trainer would receive it: its OT and
        // language when the card fixes them, what it holds, knows and is caught in, whether the copy is legal, and its HOME
        // tracker under the app's setting (MendGift).
        JsonObject GiftEventList(Game game, JsonObject request)
        {
            var (versions, trainer) = Trainer(game, request);
            var items = strings.GetItemStrings(game.Context, versions[0]);
            var list = new List<(DateOnly? Date, int Card, string Key, JsonObject Entry)>();
            foreach (var (key, gift) in GiftEvents(game))
            {
                var (pk, la) = MakeGift(gift, versions, trainer);
                (pk, la, var refused) = InTrainerLanguage(gift, pk, la, trainer);
                var yourOT = YourOT(pk, trainer);
                var moves = new JsonArray();
                foreach (var move in pk.Moves)
                    if (move != 0)
                        moves.Add((JsonNode?)strings.movelist[move]);
                var date = GiftDate(gift);
                list.Add((date, gift.CardID, key, new JsonObject
                {
                    ["key"] = key, ["card_id"] = gift.CardID, ["title"] = gift.CardTitle.Trim(),
                    ["date"] = date?.ToString("yyyy-MM-dd") ?? "",
                    ["species"] = strings.specieslist[gift.Species], ["species_id"] = gift.Species,
                    ["form"] = gift.Form == 0 ? "" : ShowdownParsing.GetStringFromForm(gift.Form, strings, gift.Species, game.Context),
                    ["form_id"] = gift.Form,
                    ["level"] = pk.CurrentLevel,
                    // Never, may be (rolled like a wild one) or always.
                    ["shiny"] = gift.Shiny switch
                    {
                        Shiny.Never => "never", Shiny.Random => "random",
                        Shiny.FixedValue => pk.IsShiny ? "always" : "never", _ => "always",
                    },
                    ["tera"] = gift is ITeraTypeReadOnly tera ? strings.types[(int)tera.TeraType] : "",
                    ["ot"] = yourOT ? "" : pk.OriginalTrainerName,
                    ["trainer_id"] = yourOT ? null : pk.DisplayTID,
                    ["language"] = pk.Language == trainer.Language ? 0 : pk.Language,
                    ["ball"] = strings.balllist[pk.Ball],
                    ["held_item"] = pk.HeldItem == 0 ? "" : items[pk.HeldItem],
                    ["moves"] = moves,
                    ["legal"] = Accepted(pk, la) && refused.Length == 0,
                    ["refused"] = refused,
                    ["home_tracker"] = TrackerState(pk, la),
                }));
            }
            return new JsonObject
            {
                ["events"] = new JsonArray(list.OrderByDescending(e => e.Date ?? DateOnly.MinValue)
                    .ThenBy(e => e.Card).ThenBy(e => e.Key, StringComparer.Ordinal)
                    .Select(e => (JsonNode?)e.Entry).ToArray()),
            };
        }

        // A fresh copy of one of the game's Mystery Gift Pokemon, as the request's trainer receives it, for a trade to pass
        // on (docs/gift_simulated.md), legal under the app's HOME tracker setting (MendGift). `refused` says why no save
        // like the trainer's received a card that gives the receiver's own trainer, "" when one did: the copy names that
        // save as its OT, so it must be one the card reached, on the save's version when made for it alone
        // ("only_version", ReachedVersion) and in its language (InTrainerLanguage). A card with its own trainer is never
        // refused: its copy is a traded Pokemon, which any save may hold.
        JsonObject GiftEvent(Game game, JsonObject request)
        {
            var key = (string)request["key"]!;
            var gift = GiftEvents(game).FirstOrDefault(e => e.Key == key).Gift
                       ?? throw new ArgumentException($"PKHeX has no Mystery Gift Pokemon {key} for this game.");
            var (versions, trainer) = Trainer(game, request);
            var (pk, la) = MakeGift(gift, versions, trainer);
            var refused = "";
            if (YourOT(pk, trainer))
            {
                if (versions.Length < game.Versions.Length && !ReachedVersion(gift, versions[0]))
                    refused = NeverTo(gift, game.Versions.Where(version => ReachedVersion(gift, version)), versions[0]);
                else if (Accepted(pk, la))
                    (pk, la, refused) = InTrainerLanguage(gift, pk, la, trainer);
                else if (game.Versions.Except(versions).Where(version => MakeGift(gift, [version], trainer) is var made && Accepted(made.Pokemon, made.Legality))
                             .ToArray() is { Length: > 0 } elsewhere)
                    refused = NeverTo(gift, elsewhere, versions[0]);
            }
            if (!Accepted(pk, la) && refused.Length == 0)
                throw new InvalidDataException($"PKHeX made an illegal {strings.specieslist[gift.Species]} from card "
                                               + $"{gift.CardID}: {Plain(la).Replace("\n", " ")}");
            var reply = Describe(game, pk, la);
            reply["key"] = key;
            reply["title"] = gift.CardTitle.Trim();
            // A copy legal only with a handler cannot go to its own trainer: that save clears the handler as it receives
            // it (docs/sv.md, What a trade rewrites), and PKHeX then refuses it (HOME's starters on Scarlet/Violet, Z-A).
            reply["handled"] = YourOT(pk, trainer) && pk.CurrentHandler == 1;
            reply["your_ot"] = YourOT(pk, trainer) && pk.CurrentHandler == 0;
            reply["refused"] = refused;
            return reply;
        }

        // A card that gives the receiver's own trainer, not one of its own: the copy carries the trainer it was made for.
        static bool YourOT(PKM pk, ITrainerInfo trainer) => pk.OriginalTrainerName == trainer.OT && pk.TID16 == trainer.TID16;

        // Whether saves of `version` received the card. HOME's (cards 9000 on) reached either version's saves, whatever
        // origin they fix. Any other card that fixes the Pokemon's origin reached that version's alone (Scarlet/Violet's
        // card 1540: Violet a Koraidon, Scarlet a Miraidon); otherwise its own restriction says (PKHeX's
        // CanBeReceivedByVersion): Scarlet/Violet's RestrictVersion (1 Scarlet, 2 Violet), Let's Go's IRestrictVersion.
        static bool ReachedVersion(MysteryGift gift, GameVersion version) => gift switch
        {
            { CardID: >= 9000 } => true,
            WC9 { OriginGame: not 0 } card => (GameVersion)card.OriginGame == version,
            WB8 { OriginGame: not 0 } card => (GameVersion)card.OriginGame == version,
            WC9 { RestrictVersion: 1 } => version == GameVersion.SL,
            WC9 { RestrictVersion: 2 } => version == GameVersion.VL,
            IRestrictVersion restricted => restricted.CanBeReceivedByVersion(version),
            _ => true,
        };

        static string NeverTo(MysteryGift gift, IEnumerable<GameVersion> reached, GameVersion version) =>
            $"card {gift.CardID} gave it to {string.Join(" and ", reached.Select(VersionName))} alone, never to "
            + VersionName(version);

        // A card that gives the receiver's own trainer reaches a save in that trainer's language, and the copy is in it.
        // Where the card fixes another (Let's Go's Chinese Meltan and Melmetal, cards 1501 and 1502), the copy in the
        // trainer's language is checked: legal, it is the copy; refused, no save in that language received the card, and
        // -> why, with the copy as the card makes it. A card with its own trainer keeps its language, whoever receives it.
        (PKM Pokemon, LegalityAnalysis Legality, string Refused) InTrainerLanguage(MysteryGift gift, PKM pk,
            LegalityAnalysis la, ITrainerInfo trainer)
        {
            if (!Accepted(pk, la) || !YourOT(pk, trainer) || pk.Language == trainer.Language)
                return (pk, la, "");
            var copy = pk.Clone();
            copy.Language = trainer.Language;
            if (!copy.IsNicknamed)
                copy.ClearNickname();
            var checkedCopy = Refresh(copy);
            return Accepted(copy, checkedCopy)
                ? (copy, checkedCopy, "")
                : (pk, la, $"card {gift.CardID} gave it in {LanguageName(pk.Language)} alone, never to a save in "
                           + LanguageName(trainer.Language));
        }

        static string LanguageName(int language) => language switch
        {
            1 => "Japanese", 2 => "English", 3 => "French", 4 => "Italian", 5 => "German", 7 => "Spanish", 8 => "Korean",
            9 => "Simplified Chinese", 10 => "Traditional Chinese", 11 => "Latin American Spanish",
            _ => $"language {language}",
        };

        static string VersionName(GameVersion version) => version switch
        {
            GameVersion.GP => "Let's Go Pikachu", GameVersion.GE => "Let's Go Eevee", GameVersion.BD => "Brilliant Diamond",
            GameVersion.SP => "Shining Pearl", GameVersion.PLA => "Legends Arceus", GameVersion.SL => "Scarlet",
            GameVersion.VL => "Violet", GameVersion.ZA => "Legends Z-A", _ => version.ToString(),
        };

        // A gift made on each of the game's versions in turn (some cards come to one version only), rolled again where its
        // own check refuses a PID. The first legal copy is kept.
        (PKM Pokemon, LegalityAnalysis Legality) MakeGift(MysteryGift gift, GameVersion[] versions, ITrainerInfo trainer)
        {
            PKM? pk = null;
            LegalityAnalysis? la = null;
            foreach (var version in versions)
            {
                var receiver = new SimpleTrainerInfo(version)
                {
                    OT = trainer.OT, TID16 = trainer.TID16, SID16 = trainer.SID16,
                    Language = trainer.Language, Gender = trainer.Gender,
                };
                for (var roll = 0; roll < 8; roll++)
                {
                    pk = gift.ConvertToPKM(receiver, EncounterCriteria.Unrestricted);
                    ApplyGiftFixes(gift, pk);
                    la = MendGift(pk, receiver);
                    if (Accepted(pk, la))
                        return (pk, la);
                }
            }
            return (pk!, la!);
        }

        static void ApplyGiftFixes(MysteryGift gift, PKM pk)
        {
            if (GiftDates.Opened(gift, GiftKey(gift)) is { } opened)
            {
                pk.MetDate = opened;
                if (pk is PB7 pb7)
                    pb7.ReceivedDate = opened;
            }
            SetHomeIVs(gift, pk);
        }

        // HOME's Legends Z-A starters (cards 9031-9033) have three perfect IVs and 20 in the rest, as PKHeX's check expects
        // [WA9.HomeBaseIV]; PKHeX 26.8.26 makes them with one perfect IV and the rest at 0.
        static void SetHomeIVs(MysteryGift gift, PKM pk)
        {
            if (gift is not WA9 { IsHOMEGift: true, HomeBaseIV: > 0, FlawlessIVCount: > 0 } card ||
                pk.FlawlessIVCount == card.FlawlessIVCount)
                return;
            var ivs = Enumerable.Repeat(card.HomeBaseIV, 6).ToArray();
            foreach (var i in Enumerable.Range(0, 6).OrderBy(_ => Random.Shared.Next()).Take(card.FlawlessIVCount))
                ivs[i] = 31;
            pk.SetIVs(ivs);
        }

        // What the save that received a gift sets on it: a handler for one that arrives already handled, and the HOME
        // tracker of a gift HOME gave, which the "empty" setting leaves unset and "made" fills (docs/gui.md, The bank).
        // Unlike Mend, the event's own moves stay.
        LegalityAnalysis MendGift(PKM pk, ITrainerInfo trainer)
        {
            var la = Refresh(pk);
            if (!Accepted(pk, la) && !OnlyTrackerMissing(la) && pk.HandlingTrainerName.Length == 0)
            {
                pk.CurrentHandler = 1;
                pk.HandlingTrainerName = "POKELDN";
                pk.HandlingTrainerGender = 0;
                if (pk is IHandlerLanguage language)
                    language.HandlingTrainerLanguage = (byte)trainer.Language;
                la = Refresh(pk);
            }
            if (!Accepted(pk, la) && OnlyTrackerMissing(la) && pk is IHomeTrack { HasTracker: false } home)
            {
                home.Tracker = MadeTracker((ulong)Random.Shared.NextInt64(1, long.MaxValue));
                HomeSeen(pk);
                la = Refresh(pk);
            }
            return la;
        }

        // What HOME changes on a Pokemon it has seen, which PKHeX's check expects of one with a tracker: a Gen 9 Pokemon's
        // height copied from its scale (Legends Z-A's weight too), a Legends Z-A Alpha marked [HomeQuirks,
        // MiscScaleVerifier, MiscVerifierPA9].
        static void HomeSeen(PKM pk)
        {
            switch (pk)
            {
                case PK9 sv:
                    sv.HeightScalar = sv.Scale;
                    break;
                case PA9 za:
                    za.HeightScalar = za.WeightScalar = za.Scale;
                    if (za.IsAlpha)
                        za.RibbonMarkAlpha = true;
                    break;
            }
        }

        // The items a Sword/Shield gift may give or a gifted Pokemon may hold; the GUI lists the same set.
        static IReadOnlySet<ushort> GiftItems() => ItemStorage8SWSH.GetAllHeld().ToHashSet();

        // A Gigantamax form: the species Max Soup changes (Gigantamax.CanToggle) and Melmetal, whose factor came only from
        // Pokemon GO. The factor stays through evolution: Sword's card 1641 gave it to a Bulbasaur for its Venusaur.
        static bool CanGigantamax(ushort species, byte form) =>
            species == (ushort)PKHeX.Core.Species.Melmetal || Gigantamax.CanToggle(species, form) ||
            EvolutionTree.Evolves8.Forward.GetEvolutions(species, form).Any(e => Gigantamax.CanToggle(e.Species, e.Form));

        static IReadOnlySet<ushort> RaidRewardItems()
        {
            InventoryType[] pouches = [InventoryType.Items, InventoryType.TMHMs, InventoryType.Medicine, InventoryType.Berries,
                                       InventoryType.Balls, InventoryType.BattleItems, InventoryType.Treasure,
                                       InventoryType.Ingredients, InventoryType.Candy];
            var storage = ItemStorage9SV.Instance;
            return pouches.SelectMany(p => storage.GetItems(p).ToArray().Where(i => storage.IsLegal(p, i, 1))).ToHashSet();
        }

        JsonObject Gift(byte[] data)
        {
            if (data.Length != WC8.Size)
                throw new InvalidDataException("A WC8 record must contain 720 bytes.");
            var card = new WC8(data);
            var held = GiftItems();
            bool ValidItem(int item) => item == 0 || held.Contains((ushort)item);
            if (card.IsEntity)
            {
                if (!PersonalTable.SWSH.IsPresentInGame(card.Species, card.Form))
                    throw new InvalidDataException("This species or form is absent from Sword/Shield.");
                var blank = new PK8();
                var dummied = MoveInfo.GetDummiedMovesHashSet(EntityContext.Gen8);
                ushort[] moves = [card.Move1, card.Move2, card.Move3, card.Move4,
                                  card.RelearnMove1, card.RelearnMove2, card.RelearnMove3, card.RelearnMove4];
                foreach (var move in moves)
                    if (move > blank.MaxMoveID || MoveInfo.IsDummiedMove(dummied, move))
                        throw new InvalidDataException("This move is unavailable in Sword/Shield.");
                if (card.Level > 100 || card.Ball > blank.MaxBallID || !ValidItem(card.HeldItem))
                    throw new InvalidDataException("Invalid gift level, ball or held item.");
                if (data[0x243] > 3 || (data[0x246] > 24 && data[0x246] != 255) ||
                    data[0x247] > 4 || data[0x248] > 4 || data[0x24A] > 10)
                    throw new InvalidDataException("Invalid gift gender, nature, ability, shininess or Dynamax level.");
                if (data[0x24B] > 1 || (data[0x24B] == 1 && !CanGigantamax(card.Species, card.Form)))
                    throw new InvalidDataException("Neither this species nor its evolutions have a Gigantamax form.");
            }
            else if (card.IsItem)
            {
                for (var i = 0; i < 6; i++)
                    if (!ValidItem(card.GetItem(i)) || (card.GetItem(i) != 0 && card.GetQuantity(i) is < 1 or > 999))
                        throw new InvalidDataException("Invalid gift item or quantity; bag items only, up to 999.");
            }
            else if (card.CardType == WC8.GiftType.Clothing)
            {
                // Twelve u32 (category, index) pairs from +0x20; the setter 0x0143a450 takes categories 0..14
                // and indices 0..1023, and the redemption skips index 0xFFFFFFFF (docs/swsh_gift.md).
                for (var i = 0; i < 12; i++)
                {
                    var category = BitConverter.ToUInt32(data, 0x20 + 8 * i);
                    var index = BitConverter.ToUInt32(data, 0x24 + 8 * i);
                    if (index != uint.MaxValue && (category > 14 || index > 1023))
                        throw new InvalidDataException("Invalid clothing category or index.");
                }
            }
            else if (data[0x11] == 5)
            {
                if (BitConverter.ToUInt32(data, 0x20) is < 1 or > 9_999_999)
                    throw new InvalidDataException("Money is 1 to 9,999,999.");
            }
            else if (card.CardType != WC8.GiftType.BP)
                throw new InvalidDataException("Supported WC8 gifts are Pokemon, bag items, BP, clothing and money.");
            return new JsonObject { ["valid"] = true };
        }

        // A FireRed/LeafGreen save: its trainer, party and box contents. Sector checksums are checked by
        // pokeldn.frlg.save.sav, the same test the game runs at load; PKHeX's own note is reported beside it.
        SAV3FRLG LoadSave(JsonObject request)
        {
            var data = Convert.FromBase64String((string)request["data"]!);
            return SaveUtil.GetSaveFile(new Memory<byte>(data), "") as SAV3FRLG
                   ?? throw new InvalidDataException("This is not a FireRed or LeafGreen save PKHeX can read.");
        }

        JsonObject SaveRead(Game game, JsonObject request)
        {
            var sav = LoadSave(request);
            var party = new JsonArray();
            foreach (var pk in sav.PartyData)
                party.Add((JsonNode?)Describe(game, pk, new LegalityAnalysis(pk)));
            var boxes = new JsonArray();
            for (var b = 0; b < sav.BoxCount; b++)
            {
                var mons = new JsonArray();
                var slots = sav.GetBoxData(b);
                for (var i = 0; i < slots.Length; i++)
                    if (slots[i].Species != 0)
                        mons.Add((JsonNode?)new JsonObject { ["slot"] = i, ["species_id"] = slots[i].Species,
                                                  ["species"] = strings.specieslist[slots[i].Species],
                                                  ["level"] = slots[i].CurrentLevel, ["shiny"] = slots[i].IsShiny,
                                                  ["egg"] = slots[i].IsEgg, ["nickname"] = slots[i].Nickname });
                boxes.Add((JsonNode?)new JsonObject { ["name"] = sav.GetBoxName(b), ["mons"] = mons });
            }
            return new JsonObject
            {
                ["name"] = sav.OT, ["gender"] = sav.Gender, ["trainer_id"] = sav.DisplayTID,
                ["secret_id"] = sav.DisplaySID, ["hours"] = sav.PlayedHours, ["minutes"] = sav.PlayedMinutes,
                ["money"] = sav.Money, ["coins"] = sav.Coin, ["max_money"] = sav.MaxMoney,
                ["max_coins"] = sav.MaxCoins, ["badges"] = System.Numerics.BitOperations.PopCount((uint)sav.Badges),
                ["seen"] = sav.SeenCount, ["caught"] = sav.CaughtCount, ["japanese"] = sav.Japanese,
                ["checksum_note"] = sav.ChecksumsValid ? "" : sav.ChecksumInfo.Trim(),
                ["party"] = party, ["boxes"] = boxes,
            };
        }

        // One box's Pokemon with PKHeX's legality verdict: seconds for a full box, so the app asks per box.
        JsonObject SaveBox(Game game, JsonObject request)
        {
            var sav = LoadSave(request);
            var mons = new JsonArray();
            foreach (var pk in sav.GetBoxData((int)request["box"]!))
                mons.Add((JsonNode?)(pk.Species == 0 ? null : Describe(game, pk, new LegalityAnalysis(pk))));
            return new JsonObject { ["mons"] = mons };
        }

        // Trainer fields, then the party as listed: {"keep": n} for the save's own slot n, {"data": PK3} for a
        // Pokemon the app built. Written back through PKHeX, which recomputes every sector checksum.
        JsonObject SaveEdit(Game game, JsonObject request)
        {
            var sav = LoadSave(request);
            if (request["trainer"] is JsonObject trainer)
                foreach (var (name, value) in trainer)
                    switch (name)
                    {
                        case "name":
                            var ot = ((string)value!).Trim();
                            if (ot.Length == 0 || ot.Length > (sav.Japanese ? 5 : 7))
                                throw new ArgumentException($"A trainer name is 1 to {(sav.Japanese ? 5 : 7)} characters.");
                            sav.OT = ot;
                            break;
                        case "gender": sav.Gender = checked((byte)(int)value!); break;
                        case "money": sav.Money = Math.Min(checked((uint)(long)value!), (uint)sav.MaxMoney); break;
                        case "coins": sav.Coin = Math.Min(checked((uint)(long)value!), (uint)sav.MaxCoins); break;
                        default: throw new ArgumentException($"Unsupported edit {name}.");
                    }
            if (request["party"] is JsonArray wanted)
            {
                var old = sav.PartyData;
                var party = new List<PKM>();
                foreach (var slot in wanted)
                {
                    if (slot is not JsonObject o)
                        continue;
                    if (o["keep"] is { } keep)
                        party.Add(old[(int)keep]);
                    else
                    {
                        var pk = EntityFormat.GetFromBytes(Convert.FromBase64String((string)o["data"]!), EntityContext.Gen3) as PK3
                                 ?? throw new InvalidDataException("A party Pokemon is not a Gen 3 Pokemon.");
                        if (!pk.ChecksumValid)
                            throw new InvalidDataException("A party Pokemon's checksum is invalid.");
                        pk.ResetPartyStats();
                        party.Add(pk);
                    }
                }
                if (party.Count is 0 or > 6)
                    throw new ArgumentException("A party holds one to six Pokemon.");
                sav.PartyData = party;
            }
            var reply = SaveRead(game, new JsonObject { ["data"] = Convert.ToBase64String(sav.Write(default).Span) });
            reply["data"] = Convert.ToBase64String(sav.Write(default).Span);
            return reply;
        }

        string TeraName(MoveType type) =>
            type == (MoveType)TeraTypeUtil.Stellar ? strings.types[TeraTypeUtil.StellarTypeDisplayStringIndex]
            : (byte)type == TeraTypeUtil.OverrideNone ? "Not overridden"
            : (int)type is >= 0 and <= TeraTypeUtil.MaxType ? strings.types[(int)type] : "";

        static string TeraNameEnglish(MoveType type, GameStrings names) =>
            type == (MoveType)TeraTypeUtil.Stellar ? names.types[TeraTypeUtil.StellarTypeDisplayStringIndex]
            : (byte)type == TeraTypeUtil.OverrideNone ? "Not overridden"
            : (int)type is >= 0 and <= TeraTypeUtil.MaxType ? names.types[(int)type] : "";

        // Everything the advanced editor reads. The values are also used by the same editor's apply request;
        // PKHeX's legality check remains the final authority for whether a combination can be kept.
        JsonObject Details(PKM pk, LegalityAnalysis la, Game game)
        {
            var versions = new JsonArray();
            foreach (var version in game.Versions)
                versions.Add((JsonNode?)new JsonObject
                {
                    ["id"] = (int)version,
                    ["name"] = GameInfo.GetVersionName(version),
                });

            var stats = new JsonArray();
            var battleStats = pk.Stats; // HP, Atk, Def, Spe, SpA, SpD
            foreach (var stat in new[] { battleStats[0], battleStats[1], battleStats[2],
                                         battleStats[4], battleStats[5], battleStats[3] })
                stats.Add((JsonNode?)stat);

            var hyper = new JsonArray();
            if (pk is IHyperTrain train)
            {
                hyper.Add((JsonNode?)train.HT_HP);
                hyper.Add((JsonNode?)train.HT_ATK);
                hyper.Add((JsonNode?)train.HT_DEF);
                hyper.Add((JsonNode?)train.HT_SPA);
                hyper.Add((JsonNode?)train.HT_SPD);
                hyper.Add((JsonNode?)train.HT_SPE);
            }

            var relearn = new JsonArray();
            foreach (var move in pk.RelearnMoves)
                relearn.Add((JsonNode?)(move == 0 ? 0 : (int)move));

            var details = new JsonObject
            {
                ["version"] = (int)pk.Version,
                ["version_name"] = GameInfo.GetVersionName(pk.Version),
                ["versions"] = versions,
                ["met_location"] = pk.MetLocation,
                ["met_location_name"] = LocationName(pk, false, pk.MetLocation),
                ["met_level"] = pk.MetLevel,
                ["met_date"] = pk.MetDate?.ToString("yyyy-MM-dd") ?? "",
                ["egg_location"] = pk.EggLocation,
                ["egg_location_name"] = LocationName(pk, true, pk.EggLocation),
                ["egg_date"] = pk.EggMetDate?.ToString("yyyy-MM-dd") ?? "",
                ["is_egg"] = pk.IsEgg,
                ["hatch_counter"] = pk.IsEgg ? pk.OriginalTrainerFriendship : (byte?)null,
                ["fateful"] = pk.FatefulEncounter,
                ["encounter"] = la.EncounterOriginal.LongName,
                ["battle_version"] = pk is IBattleVersion battle ? (int)battle.BattleVersion : (int?)null,
                ["battle_version_name"] = pk is IBattleVersion battleName
                    ? GameInfo.GetVersionName(battleName.BattleVersion)
                    : "",
                ["obedience"] = pk is IObedienceLevel obedience ? obedience.ObedienceLevel : (byte?)null,
                ["stats"] = stats,
                ["hyper_train"] = hyper,
                ["hidden_power"] = pk.HPType,
                ["hidden_power_name"] = pk.HPType is >= 0 and < 18 ? strings.types[pk.HPType] : "",
                ["nature_id"] = (int)pk.StatAlignment,
                ["nature_name"] = strings.natures[(int)pk.StatAlignment],
                ["original_nature_id"] = (int)pk.Nature,
                ["original_nature_name"] = strings.natures[(int)pk.Nature],
                ["relearn"] = relearn,
                ["relearn_names"] = new JsonArray(pk.RelearnMoves.Select(m => (JsonNode?)
                    (m == 0 ? "" : m < strings.movelist.Length ? strings.movelist[m] : $"Move {m}")).ToArray()),
                ["pp_ups"] = new JsonArray(pk.Move1_PPUps, pk.Move2_PPUps, pk.Move3_PPUps, pk.Move4_PPUps),
                ["pp_ups_available"] = !pk.IsEgg && Legal.IsPPUpAvailable(pk),
                ["record_flags"] = pk is ITechRecord record ? record.Permit.RecordCountUsed : 0,
                ["move_shop"] = pk is IMoveShop8Mastery shop ? shop.GetPurchasedCount() : 0,
                ["mastered"] = pk is IMoveShop8Mastery mastered && mastered.GetMasteredRecordFlagAny(),
                ["height"] = pk is IScaledSize size ? size.HeightScalar : (byte?)null,
                ["weight"] = pk is IScaledSize sizeValue ? sizeValue.WeightScalar : (byte?)null,
                ["scale"] = pk is IScaledSize3 scale ? scale.Scale : (byte?)null,
                ["height_absolute"] = pk is IScaledSizeValue absoluteHeight ? absoluteHeight.HeightAbsolute : (float?)null,
                ["weight_absolute"] = pk is IScaledSizeValue absoluteWeight ? absoluteWeight.WeightAbsolute : (float?)null,
                ["cp"] = pk is ICombatPower combat ? combat.Stat_CP : (int?)null,
                ["size_class"] = pk is IScaledSize3 sizeClass
                    ? sizeClass.Scale == 0 ? "Mini mark" : sizeClass.Scale == 255 ? "Jumbo mark" : ""
                    : "",
                ["dynamax"] = pk is PK8 dynamax ? dynamax.DynamaxLevel : (byte?)null,
                ["gigantamax"] = pk is PK8 gmax ? gmax.CanGigantamax : (bool?)null,
                ["tera_original"] = pk is ITeraType tera ? (int)tera.TeraTypeOriginal : (int?)null,
                ["tera_original_name"] = pk is ITeraType teraOriginal
                    ? TeraName(teraOriginal.TeraTypeOriginal)
                    : "",
                ["tera_override"] = pk is ITeraType teraOverride ? (int)teraOverride.TeraTypeOverride : (int?)null,
                ["tera_override_name"] = pk is ITeraType teraOverrideName
                    ? TeraName(teraOverrideName.TeraTypeOverride)
                    : "",
                ["types"] = new JsonArray(Enumerable.Range(0, 18).Select(type =>
                    (JsonNode?)new JsonObject { ["id"] = type, ["name"] = strings.types[type] }).ToArray()),
                ["met_locations"] = LocationList(pk.Version, pk.Context, false),
                ["egg_locations"] = LocationList(pk.Version, pk.Context, true),
            };
            return details;
        }

        static string LocationName(PKM pk, bool egg, ushort location)
        {
            try
            {
                return GameInfo.GetLocationName(egg, location, (byte)pk.Format, pk.Generation, pk.Version);
            }
            catch
            {
                return location.ToString();
            }
        }

        JsonObject Describe(Game game, PKM pk, LegalityAnalysis la, bool details = false)
        {
            var accepted = Accepted(pk, la);
            var worn = Marks(pk).FirstOrDefault(r => GetRibbon(pk, r) != 0);
            var markName = worn is not null && strings.Ribbons.GetNameSafe(worn.Name, out var name) ? name : "";
            var moves = new JsonArray();
            foreach (var move in pk.Moves)
                if (move != 0)
                    moves.Add((JsonNode?)strings.movelist[move]);
            var movePp = new JsonArray();
            var movePpUps = new JsonArray();
            var moveMaxPp = new JsonArray();
            for (var i = 0; i < 4; i++)
            {
                var move = i switch { 0 => pk.Move1, 1 => pk.Move2, 2 => pk.Move3, _ => pk.Move4 };
                var pp = i switch { 0 => pk.Move1_PP, 1 => pk.Move2_PP, 2 => pk.Move3_PP, _ => pk.Move4_PP };
                var ups = i switch { 0 => pk.Move1_PPUps, 1 => pk.Move2_PPUps, 2 => pk.Move3_PPUps, _ => pk.Move4_PPUps };
                movePp.Add((JsonNode?)(move == 0 ? 0 : pp));
                movePpUps.Add((JsonNode?)(move == 0 ? 0 : ups));
                moveMaxPp.Add((JsonNode?)(move == 0 ? 0 : pk.GetMovePP(move, ups)));
            }
            var result = new JsonObject
            {
                ["data"] = Convert.ToBase64String(game.Write(pk)),
                ["format"] = pk.GetType().Name,
                ["species"] = strings.specieslist[pk.Species],
                ["species_id"] = pk.Species,
                ["form"] = pk.Form == 0 ? "" : ShowdownParsing.GetStringFromForm(pk.Form, strings, pk.Species, pk.Context),
                ["form_id"] = pk.Form,
                ["level"] = pk.CurrentLevel,
                ["shiny"] = pk.IsShiny,
                ["nickname"] = pk.Nickname,
                ["is_nicknamed"] = pk.IsNicknamed,
                ["ot"] = pk.OriginalTrainerName,
                ["ot_gender"] = pk.OriginalTrainerGender,
                ["trainer_id"] = pk.DisplayTID,
                ["secret_id"] = pk.DisplaySID,
                ["nature"] = strings.natures[(int)pk.StatAlignment],
                ["nature_id"] = (int)pk.StatAlignment,
                ["gender"] = pk.Gender,
                ["ball"] = strings.balllist[pk.Ball],
                ["ball_id"] = pk.Ball,
                ["ability"] = game.Context == EntityContext.Gen9a ? "" : strings.abilitylist[pk.Ability],
                ["ability_id"] = pk.Ability,
                ["friendship"] = pk.OriginalTrainerFriendship,
                ["tera"] = pk is ITeraTypeReadOnly tera ? TeraName(tera.TeraType) : "",
                ["held_item"] = pk.HeldItem == 0 ? "" : strings.GetItemStrings(game.Context, game.Versions[0])[pk.HeldItem],
                ["held_item_id"] = pk.HeldItem,
                ["mark_id"] = worn?.Name ?? "",
                ["mark"] = markName,
                ["moves"] = moves,
                ["move_ids"] = new JsonArray(pk.Moves.Where(m => m != 0).Select(m => (JsonNode?)(int)m).ToArray()),
                ["move_pp"] = movePp,
                ["move_pp_ups"] = movePpUps,
                ["move_max_pp"] = moveMaxPp,
                ["pp_ups_available"] = !pk.IsEgg && Legal.IsPPUpAvailable(pk),
                ["is_alpha"] = pk is IAlphaReadOnly alpha && alpha.IsAlpha,
                ["alpha_available"] = pk is IAlpha,
                ["pid"] = pk.PID,
                ["encryption_constant"] = pk.EncryptionConstant,
                ["tracker"] = (pk is IHomeTrack home ? home.Tracker : 0).ToString(),
                ["encounter"] = la.EncounterOriginal.LongName,
                ["encounter_place"] = la.EncounterOriginal is IEncounterable met ? EncounterPlace(met) : "",
                ["parsed"] = la.Parsed,
                ["home_tracker"] = TrackerState(pk, la),
                ["legal"] = accepted,
                ["report"] = la.Report(displayLanguage),
                ["problems"] = accepted ? "" : Plain(la),
                ["findings"] = accepted ? new JsonArray() : Findings(la, pk),
            };
            if (details)
                result["details"] = Details(pk, la, game);
            if (displayLanguage != "en")
            {
                // Persisted summaries and peer metadata retain the same English names as before.
                var english = GameInfo.GetStrings("en");
                result["canonical"] = new JsonObject
                {
                    ["species"] = english.specieslist[pk.Species],
                    ["form"] = pk.Form == 0 ? "" : ShowdownParsing.GetStringFromForm(pk.Form, english, pk.Species, pk.Context),
                    ["nature"] = english.natures[(int)pk.StatAlignment],
                    ["ball"] = english.balllist[pk.Ball],
                    ["ability"] = game.Context == EntityContext.Gen9a ? "" : english.abilitylist[pk.Ability],
                    ["tera"] = pk is ITeraTypeReadOnly canonicalTera ? TeraNameEnglish(canonicalTera.TeraType, english) : "",
                    ["held_item"] = pk.HeldItem == 0 ? "" : english.GetItemStrings(game.Context, game.Versions[0])[pk.HeldItem],
                    ["moves"] = new JsonArray(pk.Moves.Where(m => m != 0).Select(m => (JsonNode?)english.movelist[m]).ToArray()),
                    ["encounter"] = la.EncounterOriginal.LongName,
                };
            }
            return result;
        }

        // The Bank's battle-set card: the values a player reads in a Showdown export.
        JsonObject Battle(PKM pk)
        {
            static JsonArray Values(params int[] values)
            {
                var result = new JsonArray();
                foreach (var value in values)
                    result.Add((JsonNode?)value);
                return result;
            }

            var effort = pk switch
            {
                IAwakened av => new[] { (int)av.AV_HP, (int)av.AV_ATK, (int)av.AV_DEF, (int)av.AV_SPA, (int)av.AV_SPD, (int)av.AV_SPE },
                IGanbaru gv => new[]
                {
                    (int)Math.Min(GanbaruExtensions.TrueMax, gv.GV_HP + GanbaruExtensions.GetBias(pk.IV_HP)),
                    (int)Math.Min(GanbaruExtensions.TrueMax, gv.GV_ATK + GanbaruExtensions.GetBias(pk.IV_ATK)),
                    (int)Math.Min(GanbaruExtensions.TrueMax, gv.GV_DEF + GanbaruExtensions.GetBias(pk.IV_DEF)),
                    (int)Math.Min(GanbaruExtensions.TrueMax, gv.GV_SPA + GanbaruExtensions.GetBias(pk.IV_SPA)),
                    (int)Math.Min(GanbaruExtensions.TrueMax, gv.GV_SPD + GanbaruExtensions.GetBias(pk.IV_SPD)),
                    (int)Math.Min(GanbaruExtensions.TrueMax, gv.GV_SPE + GanbaruExtensions.GetBias(pk.IV_SPE)),
                },
                _ => new[] { pk.EV_HP, pk.EV_ATK, pk.EV_DEF, pk.EV_SPA, pk.EV_SPD, pk.EV_SPE },
            };
            var effortKind = pk switch
            {
                IAwakened => "avs",
                IGanbaru => "gvs",
                _ => "evs",
            };
            var stats = pk.Stats;   // HP, Atk, Def, Spe, SpA, SpD in PKHeX's order
            string showdown;
            var currentStrings = GameInfo.Strings;
            try
            {
                GameInfo.Strings = english;
                showdown = ShowdownParsing.GetShowdownText(pk);
            }
            catch
            {
                showdown = "";
            }
            finally
            {
                GameInfo.Strings = currentStrings;
            }
            return new JsonObject
            {
                ["ivs"] = Values(pk.IV_HP, pk.IV_ATK, pk.IV_DEF, pk.IV_SPA, pk.IV_SPD, pk.IV_SPE),
                ["effort"] = Values(effort[0], effort[1], effort[2], effort[3], effort[4], effort[5]),
                ["effort_kind"] = effortKind,
                ["stats"] = Values(stats[0], stats[1], stats[2], stats[4], stats[5], stats[3]),
                ["showdown"] = showdown,
            };
        }

        // "made" for a tracker this request filled, "empty" for one PKHeX wants and the record lacks.
        string TrackerState(PKM pk, LegalityAnalysis la)
            => pk is IHomeTrack { HasTracker: true } home && madeTrackers.Contains(home.Tracker) ? "made"
               : la.Results.Any(r => r.Result == LegalityCheckResultCode.TransferTrackerMissing) ? "empty"
               : "";

        // What is wrong, one entry per complaint: the option it belongs to ("held_item", "ball", "moves"...)
        // and PKHeX's line for it in the display language. The GUI points at the option with it.
        JsonArray Findings(LegalityAnalysis la, PKM pk)
        {
            var localizer = LegalityLocalizationContext.Create(la, displayLanguage);
            var seen = new HashSet<string>();
            var findings = new JsonArray();
            void Add(CheckIdentifier identifier, string line)
            {
                line = line.Trim();
                if (line.Length == 0 || !seen.Add(line))
                    return;
                findings.Add((JsonNode?)new JsonObject { ["field"] = Field(identifier), ["line"] = line });
            }
            for (var i = 0; i < la.Info.Moves.Length; i++)
            {
                var move = la.Info.Moves[i];
                if (!move.Valid)
                    Add(CheckIdentifier.CurrentMove, localizer.FormatMove(in move, i + 1, pk.Context));
            }
            for (var i = 0; i < la.Info.Relearn.Length; i++)
            {
                var move = la.Info.Relearn[i];
                if (!move.Valid)
                    Add(CheckIdentifier.RelearnMove, localizer.FormatMove(in move, i + 1, pk.Context));
            }
            foreach (var chk in la.Results)
                if (!chk.Valid)
                    Add(chk.Identifier, localizer.Humanize(in chk));
            return findings;
        }

        // PKHeX's check identifier -> the offer option the GUI marks.
        static string Field(CheckIdentifier identifier) => identifier switch
        {
            CheckIdentifier.HeldItem => "held_item",
            CheckIdentifier.Ball => "ball",
            CheckIdentifier.Ability => "ability",
            CheckIdentifier.Form => "form",
            CheckIdentifier.Nature => "nature",
            CheckIdentifier.Gender => "gender",
            CheckIdentifier.Level => "level",
            CheckIdentifier.Nickname => "nickname",
            CheckIdentifier.Shiny => "shiny",
            CheckIdentifier.IVs => "ivs",
            CheckIdentifier.EVs or CheckIdentifier.GVs or CheckIdentifier.AVs => "effort",
            CheckIdentifier.CurrentMove or CheckIdentifier.RelearnMove => "moves",
            _ => "encounter",
        };

        static byte[] EncryptedStored(PKM pk)
        {
            var data = new byte[pk.SIZE_STORED];
            pk.WriteEncryptedDataStored(data);
            return data;
        }

        static byte[] EncryptedParty(PKM pk)
        {
            var data = new byte[pk.SIZE_PARTY];
            pk.WriteEncryptedDataParty(data);
            return data;
        }

        static byte[] DecryptedParty(PKM pk)
        {
            var data = new byte[pk.SIZE_PARTY];
            pk.WriteDecryptedDataParty(data);
            return data;
        }

    }
}

// The offer options a request asks for; a stat array is HP, Atk, Def, SpA, SpD, Spe and -1 leaves a stat alone.
record Wish(Nature? Nature, Nature? StatNature, int? Ability, Gender? Gender, int[] IVs, int[] Effort,
            int? Item, byte? Ball, byte? Form, byte? Friendship, ushort[] Moves, int? TeraType, bool MaxPP,
            bool? Alpha, JsonObject? Details, string? Mark, string? Encounter = null, byte? Sweet = null,
            bool? Gigantamax = null, byte? DynamaxLevel = null)
{
    static readonly string[] Stats = ["hp", "atk", "def", "spa", "spd", "spe"];
    static readonly string[] StatNames = ["HP", "Attack", "Defense", "Sp. Atk", "Sp. Def", "Speed"];
    // Alcremie's sweet is its form argument, Strawberry to Ribbon.
    public const int Sweets = 7;

    public static Wish From(JsonObject? o)
    {
        int[] Read(string key)
        {
            var group = o?[key] as JsonObject;
            return [.. Stats.Select(s => group?[s] is { } v ? (int)v : -1)];
        }
        int? Number(string key)
        {
            if (o?[key] is not JsonValue value)
                return null;
            if (value.TryGetValue<int>(out var number))
                return number;
            return value.TryGetValue<byte>(out var small) ? small : null;
        }
        var ivs = Read("ivs");
        var effort = Read("effort");
        if (ivs.Any(v => v > 31) || effort.Any(v => v > 252))
            throw new ArgumentException("An IV is at most 31 and an effort value at most 252.");
        if (Number("nature") is < 0 or > 24)
            throw new ArgumentException("Unknown nature.");
        if (Number("stat_nature") is < 0 or > 24)
            throw new ArgumentException("Unknown nature.");
        if (Number("friendship") is < 0 or > 255)
            throw new ArgumentException("Friendship is at most 255.");
        if (Number("tera") is { } tera && (tera < 0 || !TeraTypeUtil.IsOverrideValid((byte)tera)))
            throw new ArgumentException("Unknown Tera Type.");
        if (Number("sweet") is < 0 or > Sweets - 1)
            throw new ArgumentException("Unknown sweet.");
        if (Number("dynamax_level") is < 0 or > 10)
            throw new ArgumentException("The Dynamax level is 0 to 10.");
        ushort[] moves = o?["moves"] is JsonArray list
            ? [.. list.Select(m => checked((ushort)(int)m!)).Where(m => m != 0).Distinct()] : [];
        if (moves.Length > 4)
            throw new ArgumentException("A Pokemon knows at most four moves.");
        return new Wish(Number("nature") is { } n ? (Nature)n : null,
            Number("stat_nature") is { } s ? (Nature)s : null, Number("ability"),
            Number("gender") is { } g ? (Gender)g : null, ivs, effort,
            Number("held_item"), Number("ball") is { } b ? checked((byte)b) : null,
            Number("form") is { } f ? checked((byte)f) : null, (byte?)Number("friendship"), moves,
            Number("tera"), (bool?)o?["max_pp"] ?? false, (bool?)o?["alpha"],
            o?["details"] as JsonObject, (string?)o?["mark"],
            (string?)o?["encounter"] is { Length: > 0 } encounter ? encounter : null,
            (byte?)Number("sweet"), (bool?)o?["gigantamax"], (byte?)Number("dynamax_level"));
    }

    public ushort[] Moveset() => [.. Moves, .. new ushort[4 - Moves.Length]];

    public EncounterCriteria Criteria(IPersonalInfo detail) => EncounterCriteria.Unrestricted with
    {
        Nature = Nature ?? PKHeX.Core.Nature.Random,
        Ability = Ability is { } a ? Permission(detail, a) : AbilityPermission.Any12H,
        IV_HP = (sbyte)IVs[0], IV_ATK = (sbyte)IVs[1], IV_DEF = (sbyte)IVs[2],
        IV_SPA = (sbyte)IVs[3], IV_SPD = (sbyte)IVs[4], IV_SPE = (sbyte)IVs[5],
    };

    static AbilityPermission Permission(IPersonalInfo detail, int ability)
    {
        var first = detail.GetAbilityAtIndex(0) == ability;
        var second = detail.AbilityCount > 1 && detail.GetAbilityAtIndex(1) == ability;
        return first && second ? AbilityPermission.Any12 : first ? AbilityPermission.OnlyFirst
            : second ? AbilityPermission.OnlySecond : AbilityPermission.OnlyHidden;
    }

    // An encounter that rolled another nature, ability or a lower IV is moved there the way a player would:
    // a mint (Sword/Shield onward), an ability capsule or patch, hyper training. The legality check judges it.
    public void Apply(PKM pk)
    {
        if (pk.Format >= 8)
        {
            if (StatNature is { } statNature)
                pk.StatAlignment = statNature;
            else if (Nature is { } originalNature)
                pk.StatAlignment = originalNature;
        }
        if (Ability is { } ability && pk.Ability != ability)
        {
            var pi = pk.PersonalInfo;
            for (var slot = 0; slot < pi.AbilityCount; slot++)
                if (pi.GetAbilityAtIndex(slot) == ability)
                {
                    pk.RefreshAbility(slot);
                    break;
                }
        }
        if (pk is IHyperTrain train && train.IsHyperTrainingAvailable() && pk.Context.IsHyperTrainingAvailable(pk.CurrentLevel))
            for (var i = 0; i < 6; i++)
                if (IVs[i] == 31 && IV(pk, i) != 31 && !train.IsHyperTrained(Battle(i)))
                    train.HyperTrainInvert(Battle(i));
        if (Moves.Length > 0)
            pk.SetMoves(Moveset());
        if (Alpha is { } alpha && pk is IAlpha target)
            target.IsAlpha = alpha;
        if (MaxPP && !pk.IsEgg && Legal.IsPPUpAvailable(pk))
            pk.SetMaximumPPUps();
        if (Item is { } item)
            pk.HeldItem = item;
        if (Ball is { } ball)
            pk.Ball = ball;
        if (TeraType is { } tera && pk is ITeraType coerce)
            coerce.SetTeraType((MoveType)tera);
        if (Sweet is { } sweet && pk is IFormArgument argument && pk.Species == (ushort)PKHeX.Core.Species.Alcremie)
            argument.FormArgument = sweet;
        if (Gigantamax is { } gmax && pk is IGigantamax g)
            g.CanGigantamax = gmax;
        if (DynamaxLevel is { } dynamax && pk is IDynamaxLevel d)
            d.DynamaxLevel = dynamax;
        // The original trainer's: a console whose player is not the original trainer writes its handler's
        // as the species' base friendship (docs/architecture.md, Offer options).
        if (Friendship is { } friendship)
            pk.OriginalTrainerFriendship = friendship;
        ApplyEffort(pk);
        // Gen 3 and 4 raise an EV past 100 (the vitamin cap) only in battle, so the record must have gained
        // experience since it was met: at least what PKHeX's EffortExpLegality says those EVs cost, below the next level.
        if (pk.Format < 5 && Effort.Any(v => v > EffortValues.MaxVitamins34) && pk.CurrentLevel < 100)
        {
            Span<int> evs = stackalloc int[6];
            pk.GetEVs(evs);
            var growth = pk.PersonalInfo.EXPGrowth;
            var met = Experience.GetEXP(pk.MetLevel, growth);
            var next = Experience.GetEXP((byte)(pk.CurrentLevel + 1), growth);
            var exp = Math.Max(pk.EXP, met + 1);
            exp += (uint)Math.Max(0, EffortExpLegality.GetRequiredEffortEXP(
                evs, exp - met, pk.IsPokerusInfected, pk.Generation, pk.Format));
            if (exp < next)
                pk.EXP = exp;
        }
    }

    // Apply, then what a legal build gets from its encounter or leaves out: every value set as asked, the game's limits
    // on the record the only ones left. Gen 3 keeps nature and gender in the PID and an ability in its species' slots.
    public void Force(PKM pk, bool shiny)
    {
        if (pk is G3PKM)
        {
            var tsv = (uint)(pk.TID16 ^ pk.SID16);
            for (var tries = 0; tries < 1_000_000; tries++)
            {
                var low = (uint)Random.Shared.Next(0x10000);
                var high = shiny ? low ^ tsv ^ (uint)Random.Shared.Next(8) : (uint)Random.Shared.Next(0x10000);
                pk.PID = high << 16 | low;
                if (pk.IsShiny == shiny && (Nature is not { } n || pk.Nature == n) && (Gender is not { } g || pk.Gender == (byte)g))
                    break;
            }
        }
        else
        {
            if (shiny != pk.IsShiny)
                pk.SetIsShiny(shiny);
            if (Nature is { } nature)
                pk.Nature = pk.StatAlignment = nature;
            if (Gender is { } gender)
                pk.Gender = (byte)gender;
            if (Ability is { } ability)
                pk.Ability = ability;
        }
        Apply(pk);
        for (var i = 0; i < 6; i++)
            if (IVs[i] >= 0)
                _ = i switch
                {
                    0 => pk.IV_HP = IVs[i], 1 => pk.IV_ATK = IVs[i], 2 => pk.IV_DEF = IVs[i],
                    3 => pk.IV_SPA = IVs[i], 4 => pk.IV_SPD = IVs[i], _ => pk.IV_SPE = IVs[i],
                };
        if (Alpha is { } alpha && pk is IAlpha a)
            a.IsAlpha = alpha;
    }

    public void ApplyEffort(PKM pk)
    {
        for (var i = 0; i < 6; i++)
        {
            if (Effort[i] < 0)
                continue;
            var v = (byte)Effort[i];
            switch (pk)
            {
                case IAwakened av:
                    av.SetAV(Battle(i), v);
                    break;
                // The effort level Legends Arceus shows is the stored value plus a bias from the IV (3 at 31).
                case IGanbaru gv:
                    gv.SetGV(Battle(i), (byte)Math.Max(0, v - GanbaruExtensions.GetBias(IV(pk, i))));
                    break;
                default:
                    _ = i switch
                    {
                        0 => pk.EV_HP = v, 1 => pk.EV_ATK = v, 2 => pk.EV_DEF = v,
                        3 => pk.EV_SPA = v, 4 => pk.EV_SPD = v, _ => pk.EV_SPE = v,
                    };
                    break;
            }
        }
    }

    // The first choice the record does not carry, in words, or null when it carries all of them.
    public string? Unmet(PKM pk, GameStrings strings)
    {
        if (Nature is { } nature && pk.Nature != nature)
            return $"a {strings.natures[(int)nature]} nature";
        if ((StatNature ?? Nature) is { } statNature && pk.StatAlignment != statNature)
            return $"a {strings.natures[(int)statNature]} nature";
        if (Ability is { } ability && pk.Ability != ability)
            return $"the ability {strings.abilitylist[ability]}";
        if (Gender is { } gender && pk.Gender != (byte)gender)
            return gender == PKHeX.Core.Gender.Female ? "a female" : "a male";
        for (var i = 0; i < 6; i++)
            if (IVs[i] >= 0 && IV(pk, i) != IVs[i] && !(IVs[i] == 31 && pk is IHyperTrain t && t.IsHyperTrained(Battle(i))))
                return $"{StatNames[i]} IV {IVs[i]}";
        if (Ball is { } ball && pk.Ball != ball)
            return $"a {strings.balllist[ball]}";
        if (Form is { } form && pk.Form != form)
            return "this form";
        if (Friendship is { } friendship && pk.OriginalTrainerFriendship != friendship)
            return $"friendship {friendship}";
        if (Sweet is { } sweet && pk is IFormArgument argument && argument.FormArgument != sweet)
            return "this sweet";
        if (Gigantamax is { } gmax && pk is IGigantamax g && g.CanGigantamax != gmax)
            return gmax ? "the Gigantamax factor" : "no Gigantamax factor";
        if (DynamaxLevel is { } dynamax && pk is IDynamaxLevel d && d.DynamaxLevel != dynamax)
            return $"Dynamax level {dynamax}";
        foreach (var move in Moves)
            if (!pk.HasMove(move))
                return $"the move {strings.movelist[move]}";
        return null;
    }

    // PKHeX's stat index order puts Speed fourth (H/A/B/S/C/D).
    static int Battle(int i) => i switch { 3 => 4, 4 => 5, 5 => 3, _ => i };

    static int IV(PKM pk, int i) => i switch
    {
        0 => pk.IV_HP, 1 => pk.IV_ATK, 2 => pk.IV_DEF, 3 => pk.IV_SPA, 4 => pk.IV_SPD, _ => pk.IV_SPE,
    };
}

record Game(GameVersion[] Versions, IPersonalTable Table, EntityContext Context, Func<PKM> Blank,
            Func<PKM, byte[]> Write)
{
    // Gen 3 keeps Unown's letter in its PID; the personal table lists one form.
    public int FormCount(ushort species) => Context == EntityContext.Gen3 && species == (ushort)Species.Unown
        ? 28 : Table[species].FormCount;

    public bool Present(ushort species, byte form) => Context == EntityContext.Gen3 && species == (ushort)Species.Unown
        ? form < 28 : Table.IsPresentInGame(species, form);
}
