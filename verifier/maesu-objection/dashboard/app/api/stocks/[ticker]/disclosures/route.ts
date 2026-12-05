import { connection } from "next/server";
import { stockDisclosures, UserError } from "@/lib/server/library";

/** 종목정보 > 공시: DART 공시 목록 (?period=1m|3m|1y&kind=A|B|C|D|E|I) */
export async function GET(req: Request, ctx: RouteContext<"/api/stocks/[ticker]/disclosures">) {
  await connection();
  const { ticker } = await ctx.params;
  const p = new URL(req.url).searchParams;
  try {
    return Response.json(await stockDisclosures(ticker, p.get("period") ?? "3m", p.get("kind") ?? "", p.get("start") ?? "", p.get("end") ?? ""));
  } catch (e) {
    return Response.json({ error: e instanceof UserError ? e.message : "공시 목록을 받지 못했습니다.", items: [] }, { status: 400 });
  }
}
