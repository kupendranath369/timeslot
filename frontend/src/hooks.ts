import { useQuery } from "@tanstack/react-query";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { QUERY_STALE } from "@/src/query-client";

export function useDashboard() {
  const { user } = useAuth();
  return useQuery({
    queryKey: ["dashboard", user?.id ?? null, user?.org_id ?? null],
    queryFn: () => api<any>("/dashboard/summary"),
    enabled: !!user,
    staleTime: QUERY_STALE.DASHBOARD,
    refetchOnWindowFocus: true,
  });
}
