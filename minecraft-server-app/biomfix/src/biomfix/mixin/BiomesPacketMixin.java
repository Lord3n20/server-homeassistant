package biomfix.mixin;

import biomfix.OhneAntixray;
import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.world.level.chunk.PalettedContainerRO;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Redirect;

/** Biome updates (season change, /fillbiome) write biome containers outside of antixray's chunk packet scope. */
@Mixin(targets = "net.minecraft.network.protocol.game.ClientboundChunksBiomesPacket$ChunkBiomeData")
public class BiomesPacketMixin {
    @Redirect(method = "extractChunkData", at = @At(value = "INVOKE",
        target = "Lnet/minecraft/world/level/chunk/PalettedContainerRO;write(Lnet/minecraft/network/FriendlyByteBuf;)V"))
    private static void biomfix$write(PalettedContainerRO<?> biomes, FriendlyByteBuf buffer) {
        OhneAntixray.run(() -> biomes.write(buffer));
    }
}
