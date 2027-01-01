package tiere;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerEntityEvents;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerTickEvents;
import net.minecraft.server.MinecraftServer;

public class Tiere implements ModInitializer {
    @Override
    public void onInitialize() {
        Karte karte = new Karte();
        ServerTickEvents.END_SERVER_TICK.register(server -> {
            if (server.getTickCount() % 10 == 0) Nachholen.alle(server);
            if (server.getTickCount() % 100 == 0) karte.aktualisieren(server);
        });
        ServerEntityEvents.ENTITY_UNLOAD.register((entity, level) -> karte.entladen(entity));
    }
}
