package seedschutz.mixin;

import org.spongepowered.asm.mixin.Final;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Shadow;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.ModifyArg;

/**
 * SeedGuard also moves the strongholds. The inner ring lies in chunks that already exist, so Eyes of Ender would
 * lead to places without a stronghold: keep the original positions (applied after SeedGuard, see priority).
 */
@Mixin(targets = "net.minecraft.world.level.chunk.ChunkGeneratorStructureState", priority = 1500)
public class FestungMixin {
    @Shadow @Final private long concentricRingsSeed;

    @ModifyArg(method = "generateRingPositions", require = 1, at = @At(value = "INVOKE",
            target = "Lnet/minecraft/util/RandomSource;setSeed(J)V"))
    private long seedschutz$original(long seed) {
        return this.concentricRingsSeed;
    }
}
