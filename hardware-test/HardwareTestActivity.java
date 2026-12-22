package dev.portalgsi.hardwaretest;

import android.app.Activity;
import android.content.Context;
import android.content.BroadcastReceiver;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.hardware.display.DisplayManager;
import android.hardware.input.InputManager;
import android.hardware.lights.Light;
import android.hardware.lights.LightState;
import android.hardware.lights.LightsManager;
import android.hardware.lights.LightsRequest;
import android.media.AudioManager;
import android.media.ToneGenerator;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.view.Display;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.io.BufferedReader;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

public final class HardwareTestActivity extends Activity
        implements InputManager.InputDeviceListener, DisplayManager.DisplayListener {
    private static final String[] PHASES = {"Attached", "Detached", "Reattached"};
    private static final String CPU_SENSOR = "/sys/class/thermal/thermal_zone1/temp";
    private static final String FAN = "/sys/devices/platform/soc/soc:pimax_soc_pwm_fan/fan";
    private static final int PANEL = 0xff172332;
    private static final int ACCENT = 0xff80dec9;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final List<InputCheck> checks = Arrays.asList(
            new InputCheck(), new InputCheck(), new InputCheck());
    private final Set<String> heldKeys = new LinkedHashSet<>();
    private final Map<Integer, Float> axes = new LinkedHashMap<>();
    private InputManager inputManager;
    private DisplayManager displayManager;
    private LinearLayout root;
    private LinearLayout content;
    private TextView devicesText;
    private TextView inputText;
    private TextView statusText;
    private TextView deviceEvents;
    private Button[] phases;
    private int phase;
    private int hotplugCount;
    private int screen;
    private int colorIndex;
    private int maxTouches;
    private int rgbColor;
    private int modeIndex = -1;
    private String lastInput = "Waiting for input";
    private String lastHotplug = "No add/remove/change events since launch";
    private String attachment = "";
    private String attachmentChange = "";
    private long attachmentSample;
    private final BroadcastReceiver attachmentReceiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            String left = intent.getStringExtra("left");
            String right = intent.getStringExtra("right");
            if (!validLink(left) || !validLink(right)) return;
            String current = "Left: " + left + " · Right: " + right;
            if (!attachment.isEmpty() && !attachment.equals(current)) {
                attachmentChange = attachment + " → " + current;
            }
            attachment = current;
            attachmentSample = android.os.SystemClock.elapsedRealtime();
            if (screen == 0) refreshInput();
        }
    };

    private static boolean validLink(String link) {
        return "Attached / wired".equals(link) || "Detached / radio".equals(link)
                || "Detached / disconnected".equals(link) || "Wired / disconnected".equals(link);
    }
    private String outputNote = "";
    private boolean fanHeard;
    private LightsManager.LightsSession rgbSession;
    private ToneGenerator tone;
    private final Runnable restoreDisplay = () -> setModePreference(0);
    private final Runnable releaseRgb = this::closeLights;
    private final Runnable updateStatus = new Runnable() {
        @Override public void run() {
            if (screen == 1) refreshStatus();
            else if (screen == 0) refreshInput();
            handler.postDelayed(this, 1500);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        inputManager = getSystemService(InputManager.class);
        displayManager = getSystemService(DisplayManager.class);
        inputManager.registerInputDeviceListener(this, handler);
        displayManager.registerDisplayListener(this, handler);
        IntentFilter filter = new IntentFilter("dev.portalgsi.hardwaretest.CONTROLLER_LINKS");
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(attachmentReceiver, filter, "android.permission.DUMP", handler,
                    Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(attachmentReceiver, filter, "android.permission.DUMP", handler);
        }
        getWindow().setStatusBarColor(0xff101823);
        getWindow().setNavigationBarColor(0xff101823);
        showScreen(0);
    }

    @Override protected void onResume() {
        super.onResume();
        handler.post(updateStatus);
    }

    @Override protected void onPause() {
        handler.removeCallbacks(updateStatus);
        handler.removeCallbacks(restoreDisplay);
        setModePreference(0);
        closeLights();
        if (tone != null) {
            tone.release();
            tone = null;
        }
        super.onPause();
    }

    @Override protected void onDestroy() {
        unregisterReceiver(attachmentReceiver);
        inputManager.unregisterInputDeviceListener(this);
        displayManager.unregisterDisplayListener(this);
        super.onDestroy();
    }

    @Override public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        if (screen == 1) refreshStatus();
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private TextView label(String text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(Color.WHITE);
        view.setPadding(dp(8), dp(6), dp(8), dp(6));
        return view;
    }

    private Button button(String text, Runnable action) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setOnClickListener(view -> action.run());
        return button;
    }

    private LinearLayout row(LinearLayout parent) {
        LinearLayout row = new LinearLayout(this);
        parent.addView(row);
        return row;
    }

    private void addButton(LinearLayout row, Button button) {
        row.addView(button, new LinearLayout.LayoutParams(0,
                LinearLayout.LayoutParams.WRAP_CONTENT, 1));
    }

    private void showScreen(int next) {
        screen = next;
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0xff101823);
        root.setPadding(dp(12), dp(6), dp(12), dp(6));
        root.addView(label("Portal Hardware Test", 22));
        LinearLayout tabs = row(root);
        Button input = button("Controllers", () -> showScreen(0));
        Button hardware = button("Display & hardware", () -> showScreen(1));
        input.setEnabled(next != 0);
        hardware.setEnabled(next != 1);
        addButton(tabs, input);
        addButton(tabs, hardware);

        ScrollView scroll = new ScrollView(this);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(content);
        setContentView(root);
        if (next == 0) buildInput();
        else buildHardware();
    }

    private void buildInput() {
        devicesText = label("", 15);
        deviceEvents = label("", 14);
        content.addView(devicesText);
        content.addView(deviceEvents);
        content.addView(label("Tap the matching attachment state, then test both halves. "
                + "Use every button, move each stick in a circle, and squeeze both triggers.", 15));
        LinearLayout selectors = row(content);
        phases = new Button[PHASES.length];
        for (int i = 0; i < phases.length; i++) {
            final int choice = i;
            phases[i] = button(PHASES[i], () -> {
                phase = choice;
                heldKeys.clear();
                axes.clear();
                lastInput = "Waiting for input";
                refreshInput();
            });
            addButton(selectors, phases[i]);
        }
        inputText = label("", 16);
        inputText.setBackgroundColor(PANEL);
        content.addView(inputText);
        LinearLayout actions = row(content);
        addButton(actions, button("Pulse controller rumble", this::rumble));
        addButton(actions, button("Reset this phase", () -> {
            InputCheck check = checks.get(phase);
            check.keys.clear();
            check.travel.clear();
            heldKeys.clear();
            axes.clear();
            lastInput = "Waiting for input";
            refreshInput();
        }));
        refreshInput();
    }

    private static boolean isController(InputDevice device) {
        return device != null && !device.isVirtual()
                && (device.getName().equals("Pi_input_1")
                || device.supportsSource(InputDevice.SOURCE_GAMEPAD)
                || device.supportsSource(InputDevice.SOURCE_JOYSTICK));
    }

    private List<InputDevice> controllers() {
        List<InputDevice> devices = new ArrayList<>();
        for (int id : inputManager.getInputDeviceIds()) {
            InputDevice device = inputManager.getInputDevice(id);
            if (isController(device)) devices.add(device);
        }
        return devices;
    }

    private List<InputDevice> portalOutputs() {
        List<InputDevice> devices = controllers();
        for (InputDevice device : devices) {
            if ("Pi_input_1".equals(device.getName())) {
                return java.util.Collections.singletonList(device);
            }
        }
        return devices.size() == 1 ? devices : java.util.Collections.emptyList();
    }

    private void refreshInput() {
        if (screen != 0) return;
        List<String> names = new ArrayList<>();
        for (InputDevice device : controllers()) names.add(device.getName());
        devicesText.setText("Android sees: " + (names.isEmpty() ? "no controllers"
                : String.join(", ", names)));
        boolean live = !attachment.isEmpty()
                && android.os.SystemClock.elapsedRealtime() - attachmentSample < 5000;
        deviceEvents.setText("Input device changes: " + hotplugCount + " · " + lastHotplug
                + "\n" + (live ? attachment : "Live attachment status requires the PC monitor.")
                + (attachmentChange.isEmpty() ? "" : "\nLast link change: " + attachmentChange));
        for (int i = 0; i < phases.length; i++) {
            InputCheck check = checks.get(i);
            phases[i].setText(PHASES[i] + "\n" + check.keys.size() + " keys · "
                    + check.travel.size() + " axes");
            phases[i].setEnabled(i != phase);
        }
        InputCheck check = checks.get(phase);
        StringBuilder text = new StringBuilder(lastInput);
        text.append("\nHeld: ").append(heldKeys.isEmpty() ? "none" : String.join(", ", heldKeys));
        text.append("\nButtons seen: ").append(check.keys.isEmpty() ? "none" : String.join(", ", check.keys));
        text.append("\n\nAxis          Live      Low      High");
        for (Map.Entry<Integer, Float> entry : axes.entrySet()) {
            Span span = check.travel.get(entry.getKey());
            text.append(String.format(Locale.ROOT, "\n%-12s %6.2f   %6.2f   %6.2f",
                    axisName(entry.getKey()), entry.getValue(),
                    span == null ? entry.getValue() : span.low,
                    span == null ? entry.getValue() : span.high));
        }
        inputText.setTypeface(android.graphics.Typeface.MONOSPACE);
        inputText.setText(text);
    }

    private static String axisName(int axis) {
        return MotionEvent.axisToString(axis).replace("AXIS_", "");
    }

    @Override public boolean dispatchKeyEvent(KeyEvent event) {
        if (screen != 0 || !isController(event.getDevice())) return super.dispatchKeyEvent(event);
        int key = event.getKeyCode();
        String name = KeyEvent.keyCodeToString(key).replace("KEYCODE_", "");
        if (event.getAction() == KeyEvent.ACTION_DOWN) {
            checks.get(phase).keys.add(name);
            heldKeys.add(name);
            lastInput = "Pressed " + name;
        } else if (event.getAction() == KeyEvent.ACTION_UP) {
            heldKeys.remove(name);
            lastInput = "Released " + name;
        }
        refreshInput();
        if (key == KeyEvent.KEYCODE_VOLUME_UP || key == KeyEvent.KEYCODE_VOLUME_DOWN
                || key == KeyEvent.KEYCODE_VOLUME_MUTE || key == KeyEvent.KEYCODE_BACK
                || key == KeyEvent.KEYCODE_POWER || key == KeyEvent.KEYCODE_HOME) {
            return super.dispatchKeyEvent(event);
        }
        return true;
    }

    @Override public boolean dispatchGenericMotionEvent(MotionEvent event) {
        InputDevice device = event.getDevice();
        if (screen != 0 || !isController(device) || event.getAction() != MotionEvent.ACTION_MOVE
                || !event.isFromSource(InputDevice.SOURCE_JOYSTICK)) {
            return super.dispatchGenericMotionEvent(event);
        }
        InputCheck check = checks.get(phase);
        for (InputDevice.MotionRange range : device.getMotionRanges()) {
            if (range.getSource() != event.getSource()) continue;
            int axis = range.getAxis();
            float value = event.getAxisValue(axis);
            axes.put(axis, value);
            Span span = check.travel.get(axis);
            float neutral = range.getMin() > 0 ? range.getMin() : 0;
            float threshold = Math.max(range.getFlat(), range.getRange() * 0.015f);
            for (int i = 0; i < event.getHistorySize(); i++) {
                span = recordAxis(check, axis, span, event.getHistoricalAxisValue(axis, i),
                        neutral, threshold);
            }
            recordAxis(check, axis, span, value, neutral, threshold);
        }
        refreshInput();
        return true;
    }

    private static Span recordAxis(InputCheck check, int axis, Span span, float value,
            float neutral, float threshold) {
        if (span == null && Math.abs(value - neutral) > threshold) {
            span = new Span(neutral);
            check.travel.put(axis, span);
        }
        if (span != null) {
            span.low = Math.min(span.low, value);
            span.high = Math.max(span.high, value);
        }
        return span;
    }

    private void rumble() {
        for (InputDevice device : portalOutputs()) {
            Vibrator vibrator = Build.VERSION.SDK_INT >= 31
                    ? device.getVibratorManager().getDefaultVibrator() : device.getVibrator();
            if (vibrator.hasVibrator()) {
                try {
                    vibrator.vibrate(VibrationEffect.createOneShot(250, VibrationEffect.DEFAULT_AMPLITUDE));
                    lastInput = "Rumble requested. Check that you can feel it.";
                } catch (SecurityException exception) {
                    lastInput = "Android denied the controller vibration request.";
                }
                refreshInput();
                return;
            }
        }
        lastInput = "Android exposes no vibrator for the selected controller.";
        refreshInput();
    }

    private void deviceEvent(int id, String action) {
        hotplugCount++;
        InputDevice device = inputManager.getInputDevice(id);
        lastHotplug = action + " " + (device == null ? "device " + id : device.getName());
        heldKeys.clear();
        axes.clear();
        if (screen == 0) refreshInput();
        if (screen == 1) refreshStatus();
    }

    @Override public void onInputDeviceAdded(int id) { deviceEvent(id, "Added"); }
    @Override public void onInputDeviceRemoved(int id) { deviceEvent(id, "Removed"); }
    @Override public void onInputDeviceChanged(int id) { deviceEvent(id, "Changed"); }

    private void buildHardware() {
        statusText = label("", 16);
        statusText.setBackgroundColor(PANEL);
        content.addView(statusText);
        LinearLayout displayActions = row(content);
        addButton(displayActions, button("Colors & multitouch", this::showPattern));
        addButton(displayActions, button("Preview next display mode", this::previewDisplay));
        LinearLayout hardwareActions = row(content);
        addButton(hardwareActions, button("Speaker tone", this::playTone));
        addButton(hardwareActions, button("Pulse controller RGB", this::pulseRgb));
        addButton(hardwareActions, button("Record fan heard", () -> {
            fanHeard = true;
            refreshStatus();
        }));
        refreshStatus();
    }

    private static String readNode(String path) {
        try (BufferedReader reader = Files.newBufferedReader(Paths.get(path))) {
            String value = reader.readLine();
            return value == null ? "" : value.trim();
        } catch (IOException | SecurityException exception) {
            return "";
        }
    }

    private void refreshStatus() {
        Display display = getDisplayCompat();
        Display.Mode current = display.getMode();
        StringBuilder status = new StringBuilder("Active display mode: ").append(formatMode(current));
        status.append("\nWindow: ").append(root.getWidth()).append(" × ").append(root.getHeight())
                .append(" px · density ").append(getResources().getDisplayMetrics().densityDpi)
                .append(" dpi · rotation ").append(display.getRotation() * 90).append("°");
        status.append("\nSupported display modes: ");
        List<String> modes = new ArrayList<>();
        for (Display.Mode mode : display.getSupportedModes()) modes.add(formatMode(mode));
        status.append(String.join(" / ", modes));
        status.append("\nMultitouch peak: ").append(maxTouches);
        Intent battery = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (battery != null) {
            int temperature = battery.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Integer.MIN_VALUE);
            status.append("\nPower: ").append(battery.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
                    ? "plugged in" : "unplugged");
            if (temperature != Integer.MIN_VALUE) {
                status.append(String.format(Locale.ROOT, " · battery %.1f °C", temperature / 10f));
            }
        }
        PowerManager power = getSystemService(PowerManager.class);
        int thermal = power.getCurrentThermalStatus();
        String[] statuses = {"none", "light", "moderate", "severe", "critical", "emergency", "shutdown"};
        status.append("\nAndroid thermal status: ").append(thermal >= 0 && thermal < statuses.length
                ? statuses[thermal] : "unknown");
        String sensor = readNode(CPU_SENSOR);
        if (sensor.matches("-?[0-9]{1,7}")) {
            status.append(String.format(Locale.ROOT, " · CPU %.1f °C", Integer.parseInt(sensor) / 1000f));
        }
        String fan = readNode(FAN);
        status.append("\nFan: ").append(fan.isEmpty() ? "readback unavailable" : fan)
                .append(" · manual PWM test unavailable");
        if (fanHeard) status.append(" · user heard fan");
        status.append("\nController RGB: ").append(hasPublicRgb()
                ? "Android input light available" : "no Android RGB endpoint exposed");
        if (!outputNote.isEmpty()) status.append("\n").append(outputNote);
        statusText.setText(status);
    }

    private Display getDisplayCompat() {
        return Build.VERSION.SDK_INT >= 30 ? getDisplay() : getWindowManager().getDefaultDisplay();
    }

    private static String formatMode(Display.Mode mode) {
        return String.format(Locale.ROOT, "%d × %d @ %.1f Hz",
                mode.getPhysicalWidth(), mode.getPhysicalHeight(), mode.getRefreshRate());
    }

    private void setModePreference(int mode) {
        WindowManager.LayoutParams attributes = getWindow().getAttributes();
        attributes.preferredDisplayModeId = mode;
        getWindow().setAttributes(attributes);
    }

    private void previewDisplay() {
        Display.Mode[] modes = getDisplayCompat().getSupportedModes();
        if (modes.length < 2) {
            outputNote = "This display exposes one selectable mode.";
        } else {
            if (modeIndex < 0) {
                int current = getDisplayCompat().getMode().getModeId();
                for (int i = 0; i < modes.length; i++) {
                    if (modes[i].getModeId() == current) modeIndex = i;
                }
            }
            modeIndex = (modeIndex + 1) % modes.length;
            setModePreference(modes[modeIndex].getModeId());
            handler.removeCallbacks(restoreDisplay);
            handler.postDelayed(restoreDisplay, 8000);
            outputNote = "Requested " + formatMode(modes[modeIndex]) + " for 8 seconds.";
        }
        refreshStatus();
    }

    @Override public void onDisplayAdded(int id) {}
    @Override public void onDisplayRemoved(int id) {}
    @Override public void onDisplayChanged(int id) {
        if (screen == 1) refreshStatus();
    }

    private void showPattern() {
        screen = 2;
        colorIndex = 0;
        setContentView(new PatternView(this));
    }

    @Override public void onBackPressed() {
        if (screen == 2) showScreen(1);
        else super.onBackPressed();
    }

    private void playTone() {
        try {
            if (tone == null) tone = new ToneGenerator(AudioManager.STREAM_MUSIC, 35);
            outputNote = tone.startTone(ToneGenerator.TONE_CDMA_PIP, 350)
                    ? "Tone requested. Listen for the speaker output."
                    : "Android could not start the test tone.";
        } catch (RuntimeException exception) {
            outputNote = "Android could not open the tone output.";
        }
        refreshStatus();
    }

    private boolean hasPublicRgb() {
        if (Build.VERSION.SDK_INT < 31) return false;
        try {
            for (InputDevice device : portalOutputs()) {
                for (Light light : device.getLightsManager().getLights()) {
                    if (light.hasRgbControl()) return true;
                }
            }
        } catch (SecurityException | IllegalStateException exception) {
            return false;
        }
        return false;
    }

    private void pulseRgb() {
        closeLights();
        if (Build.VERSION.SDK_INT >= 31) {
            try {
                for (InputDevice device : portalOutputs()) {
                    LightsManager manager = device.getLightsManager();
                    LightsRequest.Builder request = new LightsRequest.Builder();
                    int[] colors = {0xff600000, 0xff006000, 0xff000060};
                    boolean found = false;
                    for (Light light : manager.getLights()) {
                        if (!light.hasRgbControl()) continue;
                        request.addLight(light, new LightState.Builder().setColor(colors[rgbColor]).build());
                        found = true;
                    }
                    if (found) {
                        rgbSession = manager.openSession();
                        rgbSession.requestLights(request.build());
                        rgbColor = (rgbColor + 1) % colors.length;
                        handler.postDelayed(releaseRgb, 700);
                        outputNote = "RGB pulse requested for 700 ms. Check the controller lights.";
                        refreshStatus();
                        return;
                    }
                }
            } catch (SecurityException | IllegalStateException | IllegalArgumentException exception) {
                closeLights();
                outputNote = "Android did not accept the RGB request.";
                refreshStatus();
                return;
            }
        }
        outputNote = "No controllable RGB light is available through Android's input API.";
        refreshStatus();
    }

    private void closeLights() {
        handler.removeCallbacks(releaseRgb);
        if (rgbSession != null) {
            try {
                rgbSession.close();
            } catch (IllegalStateException | SecurityException exception) {
                // A disconnected controller can invalidate its light session.
            } finally {
                rgbSession = null;
            }
        }
    }

    private static final class InputCheck {
        final Set<String> keys = new LinkedHashSet<>();
        final Map<Integer, Span> travel = new LinkedHashMap<>();
    }

    private static final class Span {
        float low;
        float high;

        Span(float value) {
            low = value;
            high = value;
        }
    }

    private final class PatternView extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Map<Integer, float[]> points = new LinkedHashMap<>();
        private final int[] colors = {Color.BLACK, Color.WHITE, Color.RED, Color.GREEN, Color.BLUE};

        PatternView(Context context) {
            super(context);
            setContentDescription("Display color and multitouch test");
            setClickable(true);
        }

        @Override protected void onDraw(Canvas canvas) {
            canvas.drawColor(colors[colorIndex]);
            paint.setColor(Color.BLACK);
            canvas.drawRect(0, 0, getWidth(), dp(48), paint);
            paint.setColor(ACCENT);
            paint.setTextSize(dp(14));
            canvas.drawText("Tap top to change color · Back to exit · " + points.size()
                    + " touches · Peak " + maxTouches + " · " + getWidth() + " × " + getHeight()
                    + " px", dp(10), dp(30), paint);
            for (float[] point : points.values()) {
                paint.setColor(Color.BLACK);
                canvas.drawCircle(point[0], point[1], dp(15), paint);
                paint.setColor(ACCENT);
                canvas.drawCircle(point[0], point[1], dp(11), paint);
            }
        }

        @Override public boolean onTouchEvent(MotionEvent event) {
            int action = event.getActionMasked();
            if (action == MotionEvent.ACTION_DOWN && event.getY() < dp(48)) {
                colorIndex = (colorIndex + 1) % colors.length;
                performClick();
            }
            points.clear();
            if (action != MotionEvent.ACTION_UP && action != MotionEvent.ACTION_CANCEL) {
                for (int i = 0; i < event.getPointerCount(); i++) {
                    if (action == MotionEvent.ACTION_POINTER_UP && i == event.getActionIndex()) continue;
                    points.put(event.getPointerId(i), new float[]{event.getX(i), event.getY(i)});
                }
            }
            maxTouches = Math.max(maxTouches, points.size());
            invalidate();
            return true;
        }

        @Override public boolean performClick() {
            super.performClick();
            return true;
        }
    }
}
