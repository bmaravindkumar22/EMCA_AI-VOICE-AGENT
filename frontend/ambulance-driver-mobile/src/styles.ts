import { StyleSheet } from "react-native";

const INK = "#14202b";
const MUTED = "#5a6875";
const LINE = "#d5dce3";
const RED = "#c4261d";
const BLUE = "#1b59b5";
const GREEN = "#1e7a46";

export const styles = StyleSheet.create({
  loginBox: { padding: 24, paddingTop: 64, gap: 10 },
  loginTitle: { color: INK, fontSize: 30, fontWeight: "800", marginBottom: 12 },
  error: { color: RED, fontSize: 16 },
  navBtnWide: { backgroundColor: BLUE, padding: 18, borderRadius: 6, marginTop: 8 },
  link: { color: BLUE, fontSize: 15, textDecorationLine: "underline" },
  safe: { flex: 1, backgroundColor: "#ffffff" },
  container: { padding: 20, gap: 20 },
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  title: { color: INK, fontSize: 22, fontWeight: "700" },
  wsBadge: { fontSize: 14, fontWeight: "600" },
  wsLive: { color: GREEN },
  wsDown: { color: RED },
  card: { gap: 10, borderTopWidth: 1, borderTopColor: LINE, paddingTop: 16 },
  label: { color: MUTED, fontSize: 14 },
  input: { color: INK, borderWidth: 1, borderColor: "#b8c2cc", borderRadius: 6, padding: 12, fontSize: 16 },
  unitRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  unitChip: { borderWidth: 1, borderColor: "#b8c2cc", paddingHorizontal: 12, paddingVertical: 10, borderRadius: 6 },
  unitChipActive: { borderColor: BLUE, borderWidth: 2, backgroundColor: "#e8eef8" },
  unitText: { color: INK, fontSize: 15, fontWeight: "600" },
  statusRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginTop: 8 },
  statusValue: { color: INK, fontSize: 24, fontWeight: "700", textTransform: "capitalize" },
  muted: { color: MUTED, fontSize: 14 },
  notice: { color: INK, fontSize: 15, backgroundColor: "#eef1f4", padding: 10, borderRadius: 6 },
  dutyBtn: { paddingHorizontal: 20, paddingVertical: 16, borderRadius: 6 },
  dutyOn: { backgroundColor: GREEN },
  dutyOff: { backgroundColor: "#4a5866" },
  btnText: { color: "#fff", fontSize: 16, fontWeight: "700", textAlign: "center" },
  missionCard: { gap: 12, borderTopWidth: 8, borderTopColor: RED, paddingTop: 14 },
  sevBadge: { color: RED, fontWeight: "700", fontSize: 16, textTransform: "capitalize" },
  missionAddr: { color: INK, fontSize: 24, fontWeight: "700" },
  missionSummary: { color: INK, fontSize: 16 },
  actionRow: { flexDirection: "row", gap: 10 },
  navBtn: { flex: 1, backgroundColor: BLUE, padding: 18, borderRadius: 6 },
  callBtn: { flex: 1, backgroundColor: INK, padding: 18, borderRadius: 6 },
  stepBtn: { backgroundColor: "#4a5866", padding: 16, borderRadius: 6 },
  stepBtnActive: { backgroundColor: GREEN },
  modalBackdrop: { flex: 1, backgroundColor: "rgba(20,32,43,0.85)", justifyContent: "flex-end" },
  modalCard: { backgroundColor: "#fff", borderTopWidth: 10, borderTopColor: RED, padding: 24, gap: 10 },
  modalTimer: { color: RED, fontSize: 18, fontWeight: "700" },
  modalSev: { color: INK, fontSize: 30, fontWeight: "800", textTransform: "capitalize" },
  modalText: { color: INK, fontSize: 20, fontWeight: "700" },
  modalAddr: { color: INK, fontSize: 18 },
  modalSummary: { color: MUTED, fontSize: 16 },
  modalButtons: { flexDirection: "row", gap: 12, marginTop: 14 },
  rejectBtn: { flex: 1, backgroundColor: "#4a5866", padding: 20, borderRadius: 6 },
  acceptBtn: { flex: 2, backgroundColor: GREEN, padding: 20, borderRadius: 6 }
});
