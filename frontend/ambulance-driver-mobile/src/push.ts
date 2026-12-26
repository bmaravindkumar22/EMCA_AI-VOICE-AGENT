import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import { Platform } from "react-native";

Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowAlert: true, shouldPlaySound: true, shouldSetBadge: false })
});

/** The phone's push address. Throws with the reason if job alerts cannot reach this phone. */
export async function getPushToken(): Promise<string> {
  if (!Device.isDevice) throw new Error("push needs a real phone");
  if (Platform.OS === "android") {
    await Notifications.setNotificationChannelAsync("jobs", {
      name: "Emergency jobs",
      importance: Notifications.AndroidImportance.MAX,
      vibrationPattern: [0, 500, 300, 500]
    });
  }
  const { status } = await Notifications.requestPermissionsAsync();
  if (status !== "granted") throw new Error("notifications are turned off");
  const projectId = Constants.expoConfig?.extra?.eas?.projectId;
  if (!projectId) throw new Error("this build has no Expo project ID");
  return (await Notifications.getExpoPushTokenAsync({ projectId })).data;
}
