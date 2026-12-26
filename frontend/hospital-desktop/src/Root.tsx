import { useEffect, useState } from "react";
import App from "./App";
import { getToken } from "./api";
import { Login } from "./Login";

export default function Root() {
  const [signedIn, setSignedIn] = useState(Boolean(getToken()));
  useEffect(() => {
    const leave = () => setSignedIn(false);
    window.addEventListener("signed-out", leave);
    return () => window.removeEventListener("signed-out", leave);
  }, []);
  return signedIn ? <App /> : <Login onSignedIn={() => setSignedIn(true)} />;
}
