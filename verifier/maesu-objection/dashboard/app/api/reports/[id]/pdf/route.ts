import { readFile } from "node:fs/promises";
import { connection } from "next/server";
import { isValidId, pdfPath } from "@/lib/server/library";


/** 올린 원문 PDF */
export async function GET(_req: Request, ctx: RouteContext<"/api/reports/[id]/pdf">) {
  await connection();
  const { id } = await ctx.params;
  if (!isValidId(id)) return new Response("잘못된 주소입니다.", { status: 400 });
  try {
    const buf = await readFile(pdfPath(id));
    // 열 때마다 바뀌었는지 확인 (2026-11-27: 원문을 바꿔도 1시간 동안 옛 PDF 가 보이던 문제)
    return new Response(new Uint8Array(buf), { headers: { "Content-Type": "application/pdf", "Cache-Control": "no-cache" } });
  } catch {
    return new Response("원문이 없습니다.", { status: 404 });
  }
}
