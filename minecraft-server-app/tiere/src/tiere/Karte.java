package tiere;

import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.animal.allay.Allay;
import net.minecraft.world.entity.animal.wolf.Wolf;
import net.minecraft.world.level.Level;
import org.dynmap.DynmapCommonAPI;
import org.dynmap.DynmapCommonAPIListener;
import org.dynmap.markers.Marker;
import org.dynmap.markers.MarkerAPI;
import org.dynmap.markers.MarkerIcon;
import org.dynmap.markers.MarkerSet;

/**
 * Markers on the web map for tamed dogs, allays and named mobs. A marker stays at the last position while its
 * mob is unloaded (Dynmap saves it) and goes when the mob dies, despawns or no longer counts.
 */
final class Karte {
    private MarkerAPI api;
    private MarkerSet ebene;

    Karte() {
        DynmapCommonAPIListener.register(new DynmapCommonAPIListener() {
            @Override
            public void apiEnabled(DynmapCommonAPI dynmap) {
                api = dynmap.getMarkerAPI();
                ebene = api.getMarkerSet("tiere");
                if (ebene == null) ebene = api.createMarkerSet("tiere", "Tiere", null, true);
            }

            @Override
            public void apiDisabled(DynmapCommonAPI dynmap) {
                api = null;
                ebene = null;
            }
        });
    }

    private static boolean gehoertDazu(Entity e) {
        return e instanceof Mob
                && (e.hasCustomName() || e instanceof Allay || e instanceof Wolf hund && hund.isTame());
    }

    void aktualisieren(MinecraftServer server) {
        if (ebene == null) return;
        for (ServerLevel level : server.getAllLevels()) {
            String welt = level.dimension() == Level.NETHER ? "DIM-1"
                    : level.dimension() == Level.END ? "DIM1" : server.getWorldData().getLevelName();
            for (Entity e : level.getAllEntities()) {
                if (e.isAlive() && gehoertDazu(e)) setzen(e, welt);
                else if (e instanceof Mob) entfernen(e);
            }
        }
    }

    private void setzen(Entity e, String welt) {
        String id = e.getUUID().toString();
        String name = e.hasCustomName() ? e.getCustomName().getString() : e instanceof Wolf ? "Hund" : "Allay";
        MarkerIcon icon = api.getMarkerIcon(e instanceof Wolf ? "dog" : e instanceof Allay ? "star" : "pin");
        if (icon == null) icon = api.getMarkerIcon("default");
        Marker m = ebene.findMarker(id);
        if (m == null) {
            ebene.createMarker(id, name, false, welt, e.getX(), e.getY(), e.getZ(), icon, true);
            return;
        }
        // only changes: every call is written to disk and sent to the map
        if (!m.getLabel().equals(name)) m.setLabel(name);
        if (m.getMarkerIcon() != icon) m.setMarkerIcon(icon);
        if (!m.getWorld().equals(welt) || Math.abs(m.getX() - e.getX()) + Math.abs(m.getY() - e.getY())
                + Math.abs(m.getZ() - e.getZ()) >= 1) {
            m.setLocation(welt, e.getX(), e.getY(), e.getZ());
        }
    }

    void entladen(Entity e) {
        // killed or discarded; not when the chunk unloads or the mob changes the dimension
        if (e.getRemovalReason() != null && e.getRemovalReason().shouldDestroy()) entfernen(e);
    }

    private void entfernen(Entity e) {
        if (ebene == null) return;
        Marker m = ebene.findMarker(e.getUUID().toString());
        if (m != null) m.deleteMarker();
    }
}
