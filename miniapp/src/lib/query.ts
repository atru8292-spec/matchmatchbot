import { QueryClient } from "@tanstack/react-query";

// Один клиент на приложение. staleTime 15с — мини-CRM про свежесть, но без спама.
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: 1,
      refetchOnWindowFocus: true,   // вернулась во вкладку — свежие данные (ревью 2026-11-26)
    },
  },
});
