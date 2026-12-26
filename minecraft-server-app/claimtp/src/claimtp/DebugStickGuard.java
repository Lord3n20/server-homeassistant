package claimtp;

import io.github.flemmli97.flan.api.permission.BuiltinPermission;
import io.github.flemmli97.flan.claim.Claim;
import io.github.flemmli97.flan.claim.ClaimStorage;
import net.fabricmc.fabric.api.event.player.AttackBlockCallback;
import net.fabricmc.fabric.api.event.player.UseBlockCallback;
import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.SlabBlock;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.SlabType;

/**
 * Survival debug stick (mod "sds"): a right click changes a block only inside a claim in which the player may
 * build (own or trusted), never in the wilderness. Creative players are not restricted. Which blocks and
 * properties can be changed at all is set in config/SDS.json (debugstick/SDS.json).
 */
final class DebugStickGuard {
    static void register() {
        // Vanilla selects the property only once the block would have been mined; in survival make one left click
        // enough. Selecting changes nothing in the world, so no claim check is needed.
        AttackBlockCallback.EVENT.register((player, level, hand, pos, direction) -> {
            if (!(player instanceof ServerPlayer p) || !(level instanceof ServerLevel world)
                || p.isCreative() || p.isSpectator() || !p.mayBuild() || !p.getItemInHand(hand).is(Items.DEBUG_STICK)) {
                return InteractionResult.PASS;
            }
            p.getItemInHand(hand).canDestroyBlock(world.getBlockState(pos), world, pos, p);
            return InteractionResult.SUCCESS;
        });
        UseBlockCallback.EVENT.register((player, level, hand, hit) -> {
            if (!(player instanceof ServerPlayer p) || !(level instanceof ServerLevel world)
                || p.isCreative() || p.isSpectator() || !p.getItemInHand(hand).is(Items.DEBUG_STICK)) {
                return InteractionResult.PASS;
            }
            BlockPos pos = hit.getBlockPos();
            // splitting a double slab would swallow one slab (SDS.json only limits the target values)
            BlockState state = world.getBlockState(pos);
            if (state.getBlock() instanceof SlabBlock && state.getValue(SlabBlock.TYPE) == SlabType.DOUBLE) {
                return InteractionResult.FAIL;
            }
            Claim claim = ClaimStorage.get(world).getClaimAt(pos);
            if (claim != null && p.mayBuild()
                && claim.canInteract(p, BuiltinPermission.PLACE, pos, false)
                && claim.canInteract(p, BuiltinPermission.BREAK, pos, false)) {
                return InteractionResult.PASS;
            }
            p.sendOverlayMessage(Component.literal("Debug-Stick geht nur im eigenen oder vertrauten Claim.")
                .withStyle(ChatFormatting.RED));
            return InteractionResult.FAIL;
        });
    }
}
