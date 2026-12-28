import { ReactNode } from "react";

import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";

export function StackHeader({ title, right }: { title: string; right?: ReactNode }) {
  return <AuthenticatedHeader showBack title={title} right={right} />;
}
