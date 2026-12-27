import { describe, expect, it } from "vitest";
import { gapBefore, previewCell } from "./FilePreview";

describe("ячейка просмотра файла", () => {
  it("нет loaded: как в файле", () => expect(previewCell("03/04/2024", undefined, "date", "ru")).toEqual({ text: "03/04/2024", written: null }));
  it("дата загрузится в формате колонки, в файле иначе: показываем исходный текст", () => {
    expect(previewCell("03/04/2024", "2024-04-03", "date", "ru")).toEqual({ text: "03.04.2024", written: "03/04/2024" });
    expect(previewCell("03/04/2024", "2024-03-04", "date", "en")).toEqual({ text: "4 Mar 2024", written: "03/04/2024" });
  });
  it("совпадает с написанным: подписи нет", () => expect(previewCell("10", "10", "integer", "ru")).toEqual({ text: "10", written: null }));
  it("пробелы в числе не считаются отличием", () => expect(previewCell("1 000", "1000", "integer", "ru").written).toBeNull());
});

describe("пропуск между несоседними строками", () => {
  it("1, 2, 80: пропуск перед третьей; без previewAt пропусков нет", () => {
    const at = [1, 2, 80];
    expect([0, 1, 2].map((i) => gapBefore(at, i))).toEqual([false, false, true]);
    expect(gapBefore(null, 2)).toBe(false);
    expect(gapBefore([1, 2, 3], 2)).toBe(false);
  });
});
