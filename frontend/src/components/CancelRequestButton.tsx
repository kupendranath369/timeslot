import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/src/api";
import { Button } from "@/src/components/ui";
import { useToast } from "@/src/toast";

const KEYS: Record<string, string[]> = {
  leave: [
    "leaves",
    "comp-off-my-summary",
    "dashboard",
    "leave-preview",
    "workflow-pending-leaves",
    "wf-leaves-pending",
    "approvals",
    "hod-dash",
    "hr-dash",
    "principal-dash",
  ],
  regularization: ["regs", "dashboard", "approvals"],
  claim: ["claims", "dashboard", "approvals"],
};

export function CancelRequestButton({ kind, id }: { kind: "leave" | "regularization" | "claim"; id: string }) {
  const toast = useToast();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => api(`/requests/${kind}/${id}/cancel`, { method: "POST" }),
    onSuccess: () => {
      toast("Request cancelled", "info");
      KEYS[kind].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Button
      small
      variant="secondary"
      icon="close-circle-outline"
      title="Cancel request"
      loading={m.isPending}
      onPress={() => m.mutate()}
      testID={`cancel-${kind}-${id}`}
      style={{ alignSelf: "flex-start", minHeight: 44 }}
    />
  );
}
