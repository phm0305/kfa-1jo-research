import { connection } from "next/server";
import { isValidId, readMemos, saveMemo, UserError } from "@/lib/server/library";

/** 항목별 메모 전체: { "<항목 id>": { text, updatedAt } } */
export async function GET(_req: Request, ctx: RouteContext<"/api/reports/[id]/memos">) {
  await connection();
  const { id } = await ctx.params;
  if (!isValidId(id)) return Response.json({ error: "잘못된 주소입니다." }, { status: 400 });
  return Response.json({ memos: await readMemos(id) });
}

/** 메모 하나 저장: { ref: "<항목 id>", text: "..." } (빈 글이면 지운다) */
export async function PUT(req: Request, ctx: RouteContext<"/api/reports/[id]/memos">) {
  const { id } = await ctx.params;
  if (!isValidId(id)) return Response.json({ error: "잘못된 주소입니다." }, { status: 400 });
  try {
    const body = (await req.json()) as { ref?: unknown; text?: unknown };
    if (typeof body.ref !== "string" || typeof body.text !== "string") throw new UserError("메모가 오지 않았습니다.");
    return Response.json({ memos: await saveMemo(id, body.ref, body.text) });
  } catch (e) {
    return Response.json({ error: e instanceof UserError ? e.message : "메모를 저장하지 못했습니다." }, { status: 400 });
  }
}
