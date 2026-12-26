import * as Location from "expo-location";
import * as SecureStore from "expo-secure-store";
import * as TaskManager from "expo-task-manager";
import { sendLocation } from "./api";
import { loadSession } from "./session";

const TASK = "ambulance-location";

// Runs even when the app is closed to the background, so it reads everything from storage.
TaskManager.defineTask<{ locations: Location.LocationObject[] }>(TASK, async ({ data, error }) => {
  if (error) return console.error("Location task failed", error.message);
  const latest = data.locations[data.locations.length - 1];
  const session = await loadSession();
  const ambulanceId = await SecureStore.getItemAsync("ambulanceId", {
    keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK
  });
  if (!latest || !session || !ambulanceId) return;
  const { latitude, longitude, heading, speed } = latest.coords;
  try {
    await sendLocation(session, ambulanceId, latitude, longitude, heading ?? 0, Math.max(0, (speed ?? 0) * 3.6));
  } catch (err) {
    console.error("Location not sent", err);
  }
});

export async function startTracking(ambulanceId: string): Promise<void> {
  const front = await Location.requestForegroundPermissionsAsync();
  if (front.status !== "granted") throw new Error("Allow location to go on duty");
  const back = await Location.requestBackgroundPermissionsAsync();
  if (back.status !== "granted") throw new Error("Set location to \"Allow all the time\" to go on duty");
  await SecureStore.setItemAsync("ambulanceId", ambulanceId, {
    keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK
  });
  await Location.startLocationUpdatesAsync(TASK, {
    accuracy: Location.Accuracy.High,
    timeInterval: 4000,
    distanceInterval: 0,
    showsBackgroundLocationIndicator: true,
    pausesUpdatesAutomatically: false,
    foregroundService: {
      notificationTitle: "On duty",
      notificationBody: "Sharing this ambulance's location with dispatch."
    }
  });
}

export async function stopTracking(): Promise<void> {
  if (await Location.hasStartedLocationUpdatesAsync(TASK)) await Location.stopLocationUpdatesAsync(TASK);
}
