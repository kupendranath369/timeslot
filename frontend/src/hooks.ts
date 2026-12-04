import { useQuery } from "@tanstack/react-query";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";

export function useDashboard() {
  const { user } = useAuth();
  return useQuery({ queryKey: ["dashboard"], queryFn: () => api<any>("/dashboard/summary"), enabled: !!user });
}
