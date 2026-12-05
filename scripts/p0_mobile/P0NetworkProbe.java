package org.agrinest.horticalc;

import android.app.Activity;
import android.os.Process;
import android.util.Log;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

/** CI-only measurement of TCP from the actual application process. */
final class P0NetworkProbe {
    static void start(Activity activity) {
        final String stage = activity.getIntent().getStringExtra("p0_network_stage");
        final String endpoints = activity.getIntent().getStringExtra("p0_network_endpoints");
        if (stage == null || endpoints == null) return;
        if (!stage.equals("connected") && !stage.equals("relaunch")) return;
        new Thread(() -> {
            try {
                JSONObject result = new JSONObject();
                JSONArray attempts = new JSONArray();
                result.put("uid", Process.myUid());
                result.put("pid", Process.myPid());
                result.put("stage", stage);
                boolean connected = false;
                for (String endpoint : endpoints.split(",")) {
                    String[] parts = endpoint.split(":");
                    if (parts.length != 2) throw new IllegalArgumentException("Invalid IPv4 endpoint");
                    JSONObject attempt = new JSONObject();
                    attempt.put("endpoint", endpoint);
                    try (Socket socket = new Socket()) {
                        socket.connect(new InetSocketAddress(parts[0], Integer.parseInt(parts[1])), 5000);
                        attempt.put("connected", true);
                        result.put("endpoint", endpoint);
                        connected = true;
                    } catch (Exception error) {
                        attempt.put("connected", false);
                        attempt.put("error", error.toString());
                    }
                    attempts.put(attempt);
                    if (connected) break;
                }
                result.put("connected", connected);
                result.put("attempts", attempts);
                File target = new File(activity.getFilesDir(), "network-" + stage + ".json");
                File temporary = new File(activity.getFilesDir(), target.getName() + ".tmp");
                try (FileOutputStream stream = new FileOutputStream(temporary)) {
                    stream.write(result.toString().getBytes(StandardCharsets.UTF_8));
                    stream.getFD().sync();
                }
                if (!temporary.renameTo(target)) throw new IllegalStateException("Network report rename failed");
                Log.i("P0NetworkProbe", result.toString());
            } catch (Exception error) {
                Log.e("P0NetworkProbe", "Network probe failed", error);
            }
        }, "P0-native-network-probe").start();
    }
}
