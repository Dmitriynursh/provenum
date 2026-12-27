import { describe, expect, it } from "vitest";
import { errorClass, errorPlace } from "./diag";

class CoreError extends Error {}

describe("журнал окна: только класс ошибки и место", () => {
  it("класс — имя класса, а не сообщение", () => {
    expect(errorClass(new TypeError("Таблица «Зарплаты» не найдена, сумма 1 234,50"))).toBe("TypeError");
    expect(errorClass(new CoreError("секрет"))).toBe("CoreError");
    expect(errorClass("просто текст с данными")).toBe("NonError");
    expect(errorClass({ message: "объект" })).toBe("NonError");
  });
  it("место — функция и файл с номером строки, без пути и адреса", () => {
    const e = new Error("x");
    e.stack = "Error: x\n    at renderRows (http://localhost:5173/src/screens/TableRows.tsx?t=1:42:9)\n    at other (http://localhost:5173/node_modules/react.js:1:1)";
    expect(errorPlace(e)).toBe("renderRows@TableRows.tsx:42");
    const e2 = new Error("y");
    e2.stack = "Error: y\n    at C:\\Users\\Ivan\\proj\\app\\src\\lib\\sum.ts:7:1";
    expect(errorPlace(e2)).toBe("sum.ts:7");
    expect(errorPlace(e2)).not.toMatch(/Ivan|Users/);
  });
  it("стека нет — unknown; текст сообщения в место не попадает", () => {
    expect(errorPlace("строка")).toBe("unknown");
    const e = new Error("значение 777");
    e.stack = "Error: значение 777";
    expect(errorPlace(e)).toBe("unknown");
  });
});
