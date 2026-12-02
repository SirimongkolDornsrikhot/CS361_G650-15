import { LoadingState } from "@/components/data-states";

export default function Loading() {
  return (
    <div className="p-6 max-w-(--breakpoint-xl) mx-auto">
      <LoadingState title="กำลังโหลด…" />
    </div>
  );
}
