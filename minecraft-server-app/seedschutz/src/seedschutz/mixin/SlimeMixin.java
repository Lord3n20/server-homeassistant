package seedschutz.mixin;

import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.ModifyArg;
import seedschutz.Geheim;

/** Slime chunks follow from the seed and a fixed salt; use a random salt. */
@Mixin(targets = "net.minecraft.world.entity.monster.cubemob.Slime")
public class SlimeMixin {
    @ModifyArg(method = "checkSlimeSpawnRules", require = 1, index = 3, at = @At(value = "INVOKE",
            target = "Lnet/minecraft/world/level/levelgen/WorldgenRandom;seedSlimeChunk(IIJJ)Lnet/minecraft/util/RandomSource;"))
    private static long seedschutz$salt(long salt) {
        return Geheim.SLIME;
    }
}
