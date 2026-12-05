import { connection } from "next/server";
import { isValidId, reportPerformance, UserError } from "@/lib/server/library";

/** 사후 성과 정산: 작성일 이후 1·3·6·12개월 수익률, KOSPI 대비 상대수익, 목표주가 도달, 같은 종목 리포트 이력 */
export async function GET(_req: Request, ctx: RouteContext<"/api/reports/[id]/performance">) {
  await connection();
  const { id } = await ctx.params;
  if (!isValidId(id)) return Response.json({ error: "잘못된 주소입니다." }, { status: 400 });
  try {
    return Response.json(await reportPerformance(id));
  } catch (e) {
    return Response.json({ error: e instanceof UserError ? e.message : "성과를 계산하지 못했습니다." }, { status: 400 });
  }
}
