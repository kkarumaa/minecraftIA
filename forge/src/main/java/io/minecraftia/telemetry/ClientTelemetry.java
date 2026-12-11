package io.minecraftia.telemetry;

import com.google.gson.JsonArray;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.mojang.logging.LogUtils;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.UUID;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.inventory.ContainerScreen;
import net.minecraft.client.multiplayer.ClientLevel;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.client.server.IntegratedServer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.util.Mth;
import net.minecraft.world.CompoundContainer;
import net.minecraft.world.inventory.ChestMenu;
import net.minecraft.world.inventory.Slot;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.block.BedBlock;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.ChestBlock;
import net.minecraft.world.level.block.state.properties.ChestType;
import net.minecraft.world.level.block.entity.ChestBlockEntity;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.HitResult;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.event.entity.player.PlayerContainerEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;
import org.slf4j.Logger;
import org.lwjgl.glfw.GLFWNativeWin32;
import org.lwjgl.system.Platform;

@Mod.EventBusSubscriber(modid = MinecraftiaTelemetry.ID, value = Dist.CLIENT)
public final class ClientTelemetry {
    private static final Logger LOGGER = LogUtils.getLogger();
    private static final double STATIONARY_SQUARED = 1.0e-8;

    // The Forge open event runs on the integrated server thread.
    private static volatile ChestBinding serverChest;
    private record ChestBinding(IntegratedServer server, UUID player, String dimension, int menu,
                                BlockPos block, BlockPos other) {}
    private static volatile ServerStocks serverStocks;
    private record ServerStocks(ChestBinding binding, long tick, JsonArray chest, JsonArray player,
                                boolean cursorEmpty) {}

    private static ClientLevel lastLevel;
    private static LocalPlayer lastPlayer;
    private static ChestMenu lastMenu;
    private static boolean menuSynced;
    private static String session;
    private static long tick;
    private static Path output;
    private static Path temporary;
    private static boolean writeFailed;

    private ClientTelemetry() {}

    @SubscribeEvent
    public static void onOpen(PlayerContainerEvent.Open event) {
        if (!(event.getEntity() instanceof ServerPlayer player)
                || !(player.server instanceof IntegratedServer server)
                || !server.isSingleplayerOwner(player.getGameProfile())) {
            return;
        }
        serverChest = null;
        if (!(event.getContainer() instanceof ChestMenu menu)) {
            return;
        }
        BlockPos pos;
        BlockPos other = null;
        if (menu.getContainer() instanceof ChestBlockEntity chest && menu.getRowCount() == 3) {
            pos = chest.getBlockPos();
            if (player.serverLevel().getBlockEntity(pos) != chest || !vanillaChest(chest.getBlockState())
                    || chest.getBlockState().getValue(ChestBlock.TYPE) != ChestType.SINGLE) {
                return;
            }
        } else if (menu.getContainer() instanceof CompoundContainer pair && menu.getRowCount() == 6
                && player.pick(6, 1, false) instanceof BlockHitResult hit && hit.getType() == HitResult.Type.BLOCK) {
            pos = hit.getBlockPos();
            BlockState state = player.serverLevel().getBlockState(pos);
            if (!vanillaChest(state) || state.getValue(ChestBlock.TYPE) == ChestType.SINGLE) {
                return;
            }
            other = pos.relative(ChestBlock.getConnectedDirection(state));
            if (!(player.serverLevel().getBlockEntity(pos) instanceof ChestBlockEntity first)
                    || !(player.serverLevel().getBlockEntity(other) instanceof ChestBlockEntity second)
                    || second.getBlockState().getBlock() != state.getBlock()
                    || !pair.contains(first) || !pair.contains(second)) {
                return;
            }
            // Both halves name the same physical inventory, whichever half was targeted.
            if (pos.compareTo(other) > 0) {
                BlockPos swap = pos;
                pos = other;
                other = swap;
            }
        } else {
            return;
        }
        serverChest = new ChestBinding(server, player.getUUID(),
                player.serverLevel().dimension().location().toString(), menu.containerId, pos.immutable(), other);
    }

    @SubscribeEvent
    public static void onClose(PlayerContainerEvent.Close event) {
        ChestBinding binding = serverChest;
        if (binding != null && event.getEntity() instanceof ServerPlayer player
                && player.server == binding.server() && player.getUUID().equals(binding.player())
                && event.getContainer().containerId == binding.menu()) {
            serverChest = null;
            serverStocks = null;
        }
    }

    @SubscribeEvent
    public static void onServerTick(TickEvent.ServerTickEvent event) {
        ChestBinding binding = serverChest;
        if (event.phase != TickEvent.Phase.END || binding == null || event.getServer() != binding.server()) {
            return;
        }
        ServerPlayer owner = binding.server().getPlayerList().getPlayer(binding.player());
        if (owner == null || !(owner.containerMenu instanceof ChestMenu menu) || menu.containerId != binding.menu()
                || !owner.serverLevel().dimension().location().toString().equals(binding.dimension())) {
            serverStocks = null;
            return;
        }
        JsonArray chest = new JsonArray();
        for (int index = 0; index < menu.getRowCount() * 9; index++) {
            addSlot(chest, menu.getSlot(index).getItem());
        }
        JsonArray inventory = new JsonArray();
        for (ItemStack stack : owner.getInventory().items) {
            addSlot(inventory, stack);
        }
        serverStocks = new ServerStocks(binding, owner.serverLevel().getGameTime(), chest, inventory,
                                       menu.getCarried().isEmpty());
    }

    @SubscribeEvent
    public static void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        Minecraft client = Minecraft.getInstance();
        ClientLevel level = client.level;
        LocalPlayer player = client.player;
        if (level == null || player == null || player.level() != level || client.getConnection() == null) {
            if (session != null) {
                publish(client, header(false));
                session = null;
                lastLevel = null;
                lastPlayer = null;
                lastMenu = null;
            }
            return;
        }
        if (level != lastLevel || player != lastPlayer) {
            session = UUID.randomUUID().toString();
            tick = 0;
            lastLevel = level;
            lastPlayer = player;
            lastMenu = null;
        }
        publish(client, snapshot(client, level, player));
    }

    private static JsonObject header(boolean connected) {
        JsonObject frame = new JsonObject();
        frame.addProperty("version", 1);
        frame.addProperty("connected", connected);
        frame.addProperty("session_id", session);
        frame.addProperty("tick", ++tick);
        frame.addProperty("captured_unix_ms", System.currentTimeMillis());
        return frame;
    }

    private static JsonObject snapshot(Minecraft client, ClientLevel level, LocalPlayer player) {
        JsonObject frame = header(true);
        String dimension = level.dimension().location().toString();
        IntegratedServer server = client.getSingleplayerServer();
        frame.addProperty("dimension", dimension);
        frame.addProperty("integrated", server != null);
        frame.addProperty("game_tick", level.getGameTime());
        frame.addProperty("day_tick", Math.floorMod(level.getDayTime(), 24000));
        frame.addProperty("phase", level.isDay() ? "jour" : level.isNight() ? "nuit" : "inconnue");
        frame.addProperty("focused", client.isWindowActive());
        frame.addProperty("window", Long.toUnsignedString(client.getWindow().getWindow()));
        if (Platform.get() == Platform.WINDOWS) {
            frame.addProperty("hwnd", Long.toUnsignedString(GLFWNativeWin32.glfwGetWin32Window(client.getWindow().getWindow())));
            frame.addProperty("pid", ProcessHandle.current().pid());
        }
        frame.add("size", numbers(client.getWindow().getWidth(), client.getWindow().getHeight()));
        frame.add("position", numbers(player.getX(), player.getY(), player.getZ()));
        frame.add("angles", numbers(Mth.wrapDegrees(player.getYRot()), player.getXRot()));
        frame.addProperty("stationary", player.onGround() && !player.isPassenger()
                && player.getDeltaMovement().horizontalDistanceSqr() <= STATIONARY_SQUARED
                && player.distanceToSqr(player.xo, player.yo, player.zo) <= STATIONARY_SQUARED);
        frame.addProperty("empty_hands", player.getMainHandItem().isEmpty() && player.getOffhandItem().isEmpty());
        frame.addProperty("cursor_empty", player.containerMenu.getCarried().isEmpty());

        JsonArray inventory = new JsonArray();
        for (ItemStack stack : player.getInventory().items) {
            addSlot(inventory, stack);
        }
        frame.add("player_slots", inventory);

        String screen = "autre";
        ChestMenu menu = null;
        if (player.isSleeping()) {
            screen = "lit";
        } else if (client.screen == null && player.isAlive() && client.getCameraEntity() == player
                && !client.isPaused()) {
            screen = "jeu";
        } else if (client.screen instanceof ContainerScreen container
                && container.getMenu() == player.containerMenu && !client.isPaused()) {
            screen = "coffre";
            menu = container.getMenu();
        }
        frame.addProperty("screen", screen);
        if ("jeu".equals(screen) && client.hitResult instanceof BlockHitResult hit
                && hit.getType() == HitResult.Type.BLOCK) {
            BlockPos pos = hit.getBlockPos();
            BlockState block = level.getBlockState(pos);
            frame.add("target", block(pos));
            frame.addProperty("target_type", vanillaChest(block) ? "chest"
                    : block.getBlock() instanceof BedBlock ? "bed"
                    : block.is(Blocks.CRAFTING_TABLE) ? "crafting_table" : block.is(Blocks.FURNACE) ? "furnace" : null);
            if (vanillaChest(block) && block.getValue(ChestBlock.TYPE) != ChestType.SINGLE) {
                frame.add("target_chest_partner", block(pos.relative(ChestBlock.getConnectedDirection(block))));
            }
        }
        describeMenu(frame, menu, server, player, dimension);
        return frame;
    }

    private static void describeMenu(JsonObject frame, ChestMenu menu, IntegratedServer server,
                                     LocalPlayer player, String dimension) {
        if (menu != lastMenu) {
            lastMenu = menu;
            menuSynced = false;
        }
        if (menu == null) {
            return;
        }
        frame.addProperty("menu_id", menu.containerId);
        frame.addProperty("menu_revision", menu.getStateId());
        menuSynced |= menu.getStateId() != 0;
        if (!menuSynced) {
            return;
        }
        JsonArray slots = new JsonArray();
        for (int index = 0; index < menu.getRowCount() * 9; index++) {
            addSlot(slots, menu.getSlot(index).getItem());
        }
        frame.add("chest_slots", slots);
        ChestBinding binding = serverChest;
        if (binding != null && binding.server() == server && binding.menu() == menu.containerId
                && binding.player().equals(player.getUUID()) && binding.dimension().equals(dimension)
                && menu.getRowCount() == (binding.other() == null ? 3 : 6)
                && vanillaChest(player.level().getBlockState(binding.block()))) {
            frame.add("open_chest", block(binding.block()));
            if (binding.other() != null) {
                frame.add("open_chest_partner", block(binding.other()));
            }
            ServerStocks stocks = serverStocks;
            if (stocks != null && stocks.binding() == binding && stocks.chest().equals(slots)
                    && stocks.player().equals(frame.get("player_slots"))
                    && stocks.cursorEmpty() == menu.getCarried().isEmpty()) {
                frame.addProperty("server_inventory_tick", stocks.tick());
            }
            Minecraft client = Minecraft.getInstance();
            if (client.screen != null && client.screen.getClass() == ContainerScreen.class) {
                ContainerScreen container = (ContainerScreen) client.screen;
                JsonArray centers = new JsonArray();
                for (Slot slot : menu.slots) {
                    int x = container.getGuiLeft() + slot.x + 8;
                    int y = container.getGuiTop() + slot.y + 8;
                    centers.add(numbers((long) x * client.getWindow().getWidth() / container.width,
                                        (long) y * client.getWindow().getHeight() / container.height));
                }
                frame.add("menu_slot_centers", centers);
            }
        }
    }

    private static boolean vanillaChest(BlockState block) {
        return block.is(Blocks.CHEST) || block.is(Blocks.TRAPPED_CHEST);
    }

    private static JsonArray block(BlockPos pos) {
        return numbers(pos.getX(), pos.getY(), pos.getZ());
    }

    private static JsonArray numbers(Number... values) {
        JsonArray result = new JsonArray();
        for (Number value : values) {
            result.add(value);
        }
        return result;
    }

    private static void addSlot(JsonArray slots, ItemStack stack) {
        if (stack.isEmpty()) {
            slots.add(JsonNull.INSTANCE);
            return;
        }
        JsonArray data = new JsonArray();
        data.add(BuiltInRegistries.ITEM.getKey(stack.getItem()).toString());
        data.add(stack.getCount());
        slots.add(data);
    }

    private static void publish(Minecraft client, JsonObject frame) {
        try {
            if (temporary == null) {
                Path folder = Files.createDirectories(client.gameDirectory.toPath().resolve("config/minecraftia"));
                output = folder.resolve("observation.json");
                temporary = Files.createTempFile(folder, "observation-", ".tmp");
            }
            Files.writeString(temporary, frame.toString());
            // Same-directory atomic replace. No fallback to a partial update if unsupported.
            Files.move(temporary, output, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            writeFailed = false;
        } catch (IOException exc) {
            if (!writeFailed) {
                LOGGER.warn("MinecraftIA could not publish an atomic observation", exc);
            }
            writeFailed = true;
        }
    }
}
