// PDF.js 는 브라우저에서만 불러온다. 같은 문서는 한 번만 연다.
import type { PDFDocumentProxy } from "pdfjs-dist";

const docs = new Map<string, Promise<PDFDocumentProxy>>();

export function loadPdf(url: string): Promise<PDFDocumentProxy> {
  let doc = docs.get(url);
  if (!doc) {
    doc = (async () => {
      const pdfjs = await import("pdfjs-dist");
      pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
      // 글꼴을 넣지 않은 한글 PDF(데모 한빛소재 등)는 글자표(cMap)가 있어야 글자가 그려진다 (2026-11-27, 없으면 빈 종이)
      return pdfjs.getDocument({ url, cMapUrl: "/cmaps/", cMapPacked: true, standardFontDataUrl: "/standard_fonts/" }).promise;
    })();
    doc.catch(() => docs.delete(url));
    docs.set(url, doc);
  }
  return doc;
}

// 화면을 열 때마다 다른 주소 (2026-11-27: 브라우저가 예전에 1시간 저장해 둔 옛 원문을 계속 쓰던 문제). 한 화면 안에서는 같은 주소라 한 번만 받는다
const OPENED = Date.now();
export const pdfUrl = (id: string) => `/api/reports/${id}/pdf?v=${OPENED}`;
