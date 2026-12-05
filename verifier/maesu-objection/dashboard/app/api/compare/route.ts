import { connection } from "next/server";
import { compareReports, UserError } from "@/lib/server/library";

/** 리포트 비교: ?ids=a,b,c (보관함 리포트 id, 30개까지) */
export async function GET(req: Request) {
  await connection();
  const ids = (new URL(req.url).searchParams.get("ids") ?? "").split(",").filter(Boolean);
  try {
    return Response.json(await compareReports(ids));
  } catch (e) {
    return Response.json({ error: e instanceof UserError ? e.message : "비교 자료를 만들지 못했습니다.", items: [] }, { status: 400 });
  }
}
