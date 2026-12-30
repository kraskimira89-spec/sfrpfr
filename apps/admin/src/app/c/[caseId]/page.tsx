import { AdminCabinet } from "@/components/admin-cabinet";

type PageProps = {
  params: Promise<{ caseId: string }>;
  searchParams: Promise<{ focus?: string }>;
};

/** Ссылка из ops MAX / почты: /c/{uuid}?view=cases&focus=chat */
export default async function StaffCaseDeepLinkPage({ params, searchParams }: PageProps) {
  const { caseId } = await params;
  const sp = await searchParams;
  const focusRaw = (sp.focus || "chat").trim().toLowerCase();
  const focusChat = focusRaw !== "none";
  return <AdminCabinet deepLinkCaseId={caseId} deepLinkFocusChat={focusChat} />;
}
