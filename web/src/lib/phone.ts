import { useSyncExternalStore } from "react";

const query = window.matchMedia("(max-width: 639px)");
const listen = (fn: () => void) => {
  query.addEventListener("change", fn);
  return () => query.removeEventListener("change", fn);
};

// Narrow screen: what is a table elsewhere becomes cards.
export const usePhone = () => useSyncExternalStore(listen, () => query.matches);
