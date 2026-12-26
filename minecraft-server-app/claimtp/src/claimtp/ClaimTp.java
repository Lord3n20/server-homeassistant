package claimtp;

import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.exceptions.CommandSyntaxException;
import io.github.flemmli97.flan.claim.Claim;
import io.github.flemmli97.flan.claim.ClaimStorage;
import java.io.IOException;
import java.io.Reader;
import java.io.Writer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.command.v2.CommandRegistrationCallback;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.ChatFormatting;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.network.chat.ClickEvent;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.Identifier;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.storage.LevelResource;
import net.minecraft.world.phys.Vec3;

public class ClaimTp implements ModInitializer {
    private record Target(ServerLevel level, Claim claim, String name) {}

    private record Config(Item item, int price, long cooldownMillis) {}

    @Override
    public void onInitialize() {
        config(); // write the default file on the first start
        DebugStickGuard.register();
        CommandRegistrationCallback.EVENT.register((dispatcher, access, env) -> dispatcher.register(
            Commands.literal("claimtp")
                .executes(c -> run(c.getSource(), null))
                .then(Commands.argument("claim", StringArgumentType.greedyString())
                    .executes(c -> run(c.getSource(), StringArgumentType.getString(c, "claim"))))));
    }

    /** Read on every use, so a new price needs neither reload nor restart. */
    private static Config config() {
        Path file = FabricLoader.getInstance().getConfigDir().resolve("claimtp.properties");
        Properties p = new Properties();
        try {
            if (Files.notExists(file)) {
                Files.writeString(file, "# /claimtp, gilt sofort\nitem=minecraft:iron_ingot\npreis=10\nabklingzeit_minuten=30\n");
            }
            try (Reader in = Files.newBufferedReader(file)) {
                p.load(in);
            }
            Item item = BuiltInRegistries.ITEM.getValue(Identifier.parse(p.getProperty("item", "minecraft:iron_ingot").trim()));
            return new Config(item,
                Math.max(0, Integer.parseInt(p.getProperty("preis", "10").trim())),
                Math.max(0, Long.parseLong(p.getProperty("abklingzeit_minuten", "30").trim())) * 60_000);
        } catch (IOException | RuntimeException e) {
            System.err.println("[claimtp] " + file + " unlesbar, nehme Standardwerte: " + e);
            return new Config(BuiltInRegistries.ITEM.getValue(Identifier.parse("minecraft:iron_ingot")), 10, 30 * 60_000);
        }
    }

    private static List<Target> targets(MinecraftServer server, ServerPlayer player) {
        List<Target> out = new ArrayList<>();
        for (ServerLevel level : server.getAllLevels()) {
            List<Claim> claims = new ArrayList<>(ClaimStorage.get(level).allClaimsFromPlayer(player.getUUID()));
            claims.sort(Comparator.<Claim>comparingInt(c -> c.getDimensions().minX())
                .thenComparingInt(c -> c.getDimensions().minZ()));
            for (Claim claim : claims) {
                String name = claim.getClaimName();
                out.add(new Target(level, claim, name == null || name.isBlank() ? "Claim " + (out.size() + 1) : name));
            }
        }
        return out;
    }

    private static int run(CommandSourceStack source, String wanted) throws CommandSyntaxException {
        ServerPlayer player = source.getPlayerOrException();
        MinecraftServer server = source.getServer();
        List<Target> targets = targets(server, player);
        if (targets.isEmpty()) return fail(player, "Du hast noch keinen Claim (goldene Hacke).");
        Config config = config();
        Target target = targets.size() == 1 && wanted == null ? targets.get(0) : pick(targets, wanted);
        if (target == null) {
            if (wanted != null) fail(player, "Keinen Claim \"" + wanted + "\" gefunden.");
            list(player, targets, config);
            return 0;
        }

        Properties used = new Properties();
        Path file = server.getWorldPath(LevelResource.ROOT).resolve("claimtp.properties");
        try {
            if (Files.exists(file)) {
                try (Reader in = Files.newBufferedReader(file)) {
                    used.load(in);
                }
            }
        } catch (IOException | IllegalArgumentException e) {
            System.err.println("[claimtp] " + file + ": " + e);
        }
        long now = System.currentTimeMillis();
        long left = Long.parseLong(used.getProperty(player.getStringUUID(), "0")) + config.cooldownMillis() - now;
        if (left > 0) {
            long s = (left + 999) / 1000;
            return fail(player, "Abklingzeit: noch " + s / 60 + " min " + s % 60 + " s.");
        }
        int have = count(player, config.item());
        if (have < config.price()) {
            return fail(player, "Du brauchst " + price(config) + " (du hast " + have + ").");
        }
        Vec3 spot = SafeSpot.find(target.level(), target.claim().getDimensions(), target.claim().getHomePos());
        if (spot == null) {
            return fail(player, "Kein sicherer Platz in " + target.name() + ". Stell dich dort hin und nutze /flan setHome.");
        }

        player.stopRiding();
        if (player.isSleeping()) player.stopSleeping();
        if (!player.teleportTo(target.level(), spot.x, spot.y, spot.z, Set.of(), player.getYRot(), player.getXRot(), true)) {
            return fail(player, "Teleport fehlgeschlagen, nichts abgezogen.");
        }
        player.resetFallDistance();
        take(player, config.item(), config.price());
        used.setProperty(player.getStringUUID(), Long.toString(now));
        try (Writer out = Files.newBufferedWriter(file)) {
            used.store(out, "last /claimtp per player");
        } catch (IOException e) {
            System.err.println("[claimtp] " + file + ": " + e);
        }
        player.sendSystemMessage(Component.literal("Teleportiert zu " + target.name() + " (−" + price(config) + ").")
            .withStyle(ChatFormatting.GREEN));
        return 1;
    }

    private static Target pick(List<Target> targets, String wanted) {
        if (wanted == null) return null;
        for (Target t : targets) {
            if (t.name().equalsIgnoreCase(wanted)) return t;
        }
        try {
            int i = Integer.parseInt(wanted.trim());
            return i >= 1 && i <= targets.size() ? targets.get(i - 1) : null;
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static void list(ServerPlayer player, List<Target> targets, Config config) {
        player.sendSystemMessage(Component.literal("Deine Claims (anklicken oder /claimtp <Nummer>, kostet " + price(config) + "):"));
        for (int i = 0; i < targets.size(); i++) {
            Target t = targets.get(i);
            String command = "/claimtp " + (i + 1);
            String where = t.level().dimension().identifier().getPath()
                + ", " + t.claim().getDimensions().minX() + " / " + t.claim().getDimensions().minZ();
            player.sendSystemMessage(Component.literal(" " + (i + 1) + ". " + t.name() + " (" + where + ")")
                .withStyle(s -> s.withColor(ChatFormatting.AQUA).withClickEvent(new ClickEvent.RunCommand(command))));
        }
    }

    private static String price(Config config) {
        return config.price() + " × " + new ItemStack(config.item()).getHoverName().getString();
    }

    private static int count(ServerPlayer player, Item item) {
        int n = 0;
        for (int i = 0; i < player.getInventory().getContainerSize(); i++) {
            ItemStack stack = player.getInventory().getItem(i);
            if (stack.is(item)) n += stack.getCount();
        }
        return n;
    }

    private static void take(ServerPlayer player, Item item, int amount) {
        for (int i = 0; i < player.getInventory().getContainerSize() && amount > 0; i++) {
            ItemStack stack = player.getInventory().getItem(i);
            if (stack.is(item)) {
                int n = Math.min(amount, stack.getCount());
                stack.shrink(n);
                amount -= n;
            }
        }
    }

    private static int fail(ServerPlayer player, String text) {
        player.sendSystemMessage(Component.literal(text).withStyle(ChatFormatting.RED));
        return 0;
    }
}
