import React from "react";
import ReactDOM from "react-dom/client";
// self-hosted шрифты (не CDN): Golos Text — заголовки, Manrope — тело
import "@fontsource/golos-text/500.css";
import "@fontsource/golos-text/600.css";
import "@fontsource/golos-text/700.css";
import "@fontsource/manrope/400.css";
import "@fontsource/manrope/500.css";
import "@fontsource/manrope/600.css";
import "@/styles/index.css";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClient } from "@/lib/query";
import App from "@/App";
import { IS_DEMO } from "@/lib/mock";

// Демо: ни один запрос к серверу не уходит, даже если экран забыл про выдуманные данные. Иначе у того, кто вошёл в
// настоящую CRM в этом же браузере, демо могло бы показать или изменить настоящих лидов (и отправить им сообщения).
if (IS_DEMO) {
  const realFetch = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (url.includes("/api/")) return Promise.reject(new TypeError("демо: сервер не используется"));
    return realFetch(input, init);
  };
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </React.StrictMode>,
);
