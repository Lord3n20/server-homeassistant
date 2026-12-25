package claimtp;

import io.github.flemmli97.flan.claim.ClaimBox;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.SnowLayerBlock;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.levelgen.Heightmap;
import net.minecraft.world.phys.Vec3;

/** A place inside a claim where a player can stand without getting hurt. */
final class SafeSpot {
    private static final int RADIUS = 12;

    static Vec3 find(ServerLevel level, ClaimBox box, BlockPos home) {
        // Flan's default home is y == 0 or the highest block, which in the Nether is the roof
        boolean roof = level.dimensionType().hasCeiling()
            && home.getY() >= level.getMinY() + level.dimensionType().logicalHeight() - 1;
        if (roof) home = home.atY(0);
        if (home.getY() != 0 && box.insideClaim(home)) {
            Vec3 exact = stand(level, home);
            if (exact != null) return exact;
        }
        for (int r = 0; r <= RADIUS; r++) {
            for (int dx = -r; dx <= r; dx++) {
                for (int dz = -r; dz <= r; dz++) {
                    if (Math.max(Math.abs(dx), Math.abs(dz)) != r) continue;
                    int x = home.getX() + dx, z = home.getZ() + dz;
                    if (x < box.minX() || x > box.maxX() || z < box.minZ() || z > box.maxZ()) continue;
                    Vec3 spot = column(level, x, z, home.getY());
                    if (spot != null) return spot;
                }
            }
        }
        return null;
    }

    private static Vec3 column(ServerLevel level, int x, int z, int homeY) {
        level.getChunk(x >> 4, z >> 4);
        if (!level.dimensionType().hasCeiling()) {
            int top = level.getHeight(Heightmap.Types.MOTION_BLOCKING_NO_LEAVES, x, z);
            // the heightmap counts thin snow as ground on top of which to stand
            Vec3 spot = stand(level, new BlockPos(x, top, z));
            return spot != null ? spot : stand(level, new BlockPos(x, top - 1, z));
        }
        // Nether: the highest block is the roof, so take the floor closest to the home height
        int min = level.getMinY() + 1, max = level.getMinY() + level.dimensionType().logicalHeight() - 2;
        int from = Math.clamp(homeY == 0 ? 64 : homeY, min, max);
        for (int d = 0; d <= max - min; d++) {
            for (int y : new int[] {from + d, from - d}) {
                if (y < min || y > max) continue;
                Vec3 spot = stand(level, new BlockPos(x, y, z));
                if (spot != null) return spot;
            }
        }
        return null;
    }

    private static Vec3 stand(ServerLevel level, BlockPos feet) {
        if (!level.getWorldBorder().isWithinBounds(feet)) return null;
        level.getChunk(feet.getX() >> 4, feet.getZ() >> 4);
        BlockState at = level.getBlockState(feet);
        double raise = 0;
        if (at.is(Blocks.SNOW)) {
            raise = (at.getValue(SnowLayerBlock.LAYERS) - 1) * 0.125;
            if (raise > 0.5 || !free(level, feet.above(2))) return null;
        } else if (!free(level, feet)) {
            return null;
        }
        if (!free(level, feet.above())) return null;
        BlockPos below = feet.below();
        BlockState ground = level.getBlockState(below);
        if (!ground.isFaceSturdy(level, below, Direction.UP) || ground.is(Blocks.MAGMA_BLOCK)) return null;
        return new Vec3(feet.getX() + 0.5, feet.getY() + raise, feet.getZ() + 0.5);
    }

    private static boolean free(ServerLevel level, BlockPos pos) {
        BlockState state = level.getBlockState(pos);
        return state.getFluidState().isEmpty()
            && state.getCollisionShape(level, pos).isEmpty()
            && !state.is(Blocks.FIRE) && !state.is(Blocks.SOUL_FIRE)
            && !state.is(Blocks.POWDER_SNOW) && !state.is(Blocks.SWEET_BERRY_BUSH)
            && !state.is(Blocks.WITHER_ROSE) && !state.is(Blocks.COBWEB)
            && !state.is(Blocks.NETHER_PORTAL) && !state.is(Blocks.END_PORTAL);
    }
}
