package claimtp;

import io.github.flemmli97.flan.api.permission.BuiltinPermission;
import io.github.flemmli97.flan.claim.Claim;
import io.github.flemmli97.flan.claim.ClaimStorage;
import net.fabricmc.fabric.api.event.player.UseBlockCallback;
import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.item.Items;

/**
 * Survival debug stick (mod "sds"): a right click changes a block only inside a claim in which the player may
 * build (own or trusted), never in the wilderness. Creative players are not restricted. Which blocks and
 * properties can be changed at all is set in config/SDS.json (debugstick/SDS.json).
 */
final class DebugStickGuard {
    static void register() {
        UseBlockCallback.EVENT.register((player, level, hand, hit) -> {
            if (!(player instanceof ServerPlayer p) || !(level instanceof ServerLevel world)
                || p.isCreative() || p.isSpectator() || !p.getItemInHand(hand).is(Items.DEBUG_STICK)) {
                return InteractionResult.PASS;
            }
            BlockPos pos = hit.getBlockPos();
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
