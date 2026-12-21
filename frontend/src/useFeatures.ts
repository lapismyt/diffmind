import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { Features } from "./types";

const DISABLED: Features = {
  telegram_enabled: false,
  ai_enabled: false,
  password_reset_enabled: false,
  semantic_search_enabled: false,
};

export function useFeatures(): Features {
  const query = useQuery<Features>({
    queryKey: ["features"],
    queryFn: () => api<Features>("/features"),
    staleTime: 5 * 60 * 1000,
  });
  // Fail closed until the server reports which features are configured.
  return query.data ?? DISABLED;
}
