import { connection } from "next/server";
import { newsSearch, UserError } from "@/lib/server/library";

/** 뉴스 검색: ?q=검색어&when=1d|7d|30d|all&start=YYYY-MM-DD&end=YYYY-MM-DD (구글 뉴스) */
export async function GET(req: Request) {
  await connection();
  const p = new URL(req.url).searchParams;
  try {
    return Response.json(await newsSearch(p.get("q") ?? "", p.get("when") ?? "7d", p.get("start") ?? "", p.get("end") ?? ""));
  } catch (e) {
    return Response.json({ error: e instanceof UserError ? e.message : "뉴스를 받지 못했습니다.", items: [] }, { status: 400 });
  }
}
