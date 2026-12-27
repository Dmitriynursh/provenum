import { describe, expect, it } from "vitest";
import { parsePgUrl } from "./pgurl";

describe("строка подключения", () => {
  it("разбирает части, пароль отдельно и не остаётся в показанной строке", () => {
    const r = parsePgUrl("postgresql://analyst_ro:s%40cret@db.example.com:5433/clinic?sslmode=require")!;
    expect(r.pg).toEqual({ host: "db.example.com", port: 5433, database: "clinic", user: "analyst_ro", ssl: "require" });
    expect(r.password).toBe("s@cret");
    expect(r.shown).not.toContain("cret");
    expect(r.shown).toBe("postgresql://analyst_ro@db.example.com:5433/clinic?sslmode=require");
  });
  it("без пароля и порта", () => {
    const r = parsePgUrl("postgres://u@h/db")!;
    expect(r.password).toBeNull();
    expect(r.pg).toEqual({ host: "h", database: "db", user: "u" });
  });
  it("адрес в скобках и не строка подключения", () => {
    expect(parsePgUrl("postgresql://u:p@[::1]:5432/d")!.pg.host).toBe("::1");
    expect(parsePgUrl("host=localhost")).toBeNull();
    expect(parsePgUrl("")).toBeNull();
  });
});
