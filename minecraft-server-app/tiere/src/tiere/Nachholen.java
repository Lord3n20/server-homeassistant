package tiere;

import java.util.ArrayList;
import java.util.List;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.tags.FluidTags;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.animal.wolf.Wolf;

/** Vanilla dogs cannot follow over water and get left behind on long boat trips. */
final class Nachholen {
    // Must stay below the simulation distance (8 chunks = 128 blocks): dogs further away stop ticking and
    // are unloaded soon after, and an unloaded dog cannot be fetched.
    static final double ABSTAND = 100;

    static void alle(MinecraftServer server) {
        for (ServerLevel level : server.getAllLevels()) {
            List<Wolf> zurueck = new ArrayList<>(); // teleporting while iterating would change the entity list
            for (Entity e : level.getAllEntities()) {
                if (e instanceof Wolf hund && istZurueck(hund, level)) zurueck.add(hund);
            }
            for (Wolf hund : zurueck) {
                ServerPlayer besitzer = (ServerPlayer) hund.getOwner();
                hund.stopRiding();
                hund.getNavigation().stop();
                hund.teleportTo(besitzer.getX(), besitzer.getY(), besitzer.getZ());
                hund.resetFallDistance();
            }
        }
    }

    private static boolean istZurueck(Wolf hund, ServerLevel level) {
        if (!hund.isAlive() || !hund.isTame() || hund.isOrderedToSit() || hund.isLeashed()) return false;
        if (!(hund.getOwner() instanceof ServerPlayer besitzer) || besitzer.level() != level) return false;
        if (!besitzer.isAlive() || besitzer.isSpectator()) return false;
        double dx = hund.getX() - besitzer.getX(), dz = hund.getZ() - besitzer.getZ();
        if (dx * dx + dz * dz < ABSTAND * ABSTAND) return false;
        // never into the air (elytra, flying) or into lava: the dog would die there
        Entity traeger = besitzer.getRootVehicle(); // the boat, horse, ... or the player
        if (besitzer.isFallFlying() || besitzer.getAbilities().flying || traeger.isInLava()) return false;
        return traeger.onGround() || traeger.isInWater()
                || level.getFluidState(traeger.blockPosition().below()).is(FluidTags.WATER);
    }
}
