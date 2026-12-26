import React, { useState } from "react";
import { SafeAreaView, Text, TextInput, TouchableOpacity, View } from "react-native";
import { login } from "./api";
import { DEFAULT_DISPATCH_API_URL } from "./config";
import { Session } from "./session";
import { styles } from "./styles";

export function Login({ onSignedIn }: { onSignedIn: (session: Session) => void }) {
  const [apiBase, setApiBase] = useState(DEFAULT_DISPATCH_API_URL);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    setError("");
    try {
      onSignedIn(await login(apiBase, username, password));
    } catch (err) {
      console.error(err);
      setError(err instanceof Error ? err.message : "Could not sign in");
      setBusy(false);
    }
  }

  return (
    <SafeAreaView style={styles.safe}>
      <View style={styles.loginBox}>
        <Text style={styles.loginTitle}>Ambulance driver</Text>
        <Text style={styles.label}>Name</Text>
        <TextInput style={styles.input} value={username} onChangeText={setUsername} autoCapitalize="none" />
        <Text style={styles.label}>Password</Text>
        <TextInput style={styles.input} value={password} onChangeText={setPassword} secureTextEntry />
        <Text style={styles.label}>Server address</Text>
        <TextInput style={styles.input} value={apiBase} onChangeText={setApiBase} autoCapitalize="none" />
        {!!error && <Text style={styles.error}>{error}</Text>}
        <TouchableOpacity style={styles.navBtnWide} onPress={submit} disabled={busy}>
          <Text style={styles.btnText}>{busy ? "Signing in" : "Sign in"}</Text>
        </TouchableOpacity>
      </View>
    </SafeAreaView>
  );
}
