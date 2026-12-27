import { call, type Params } from "./client";
import { dedupe } from "../lib/queue";

/** result.page: две одинаковые страницы, запрошенные одновременно, идут к службе одним запросом. */
export const resultPage = (p: Params<"result.page">) => dedupe(`page:${JSON.stringify(p)}`, () => call("result.page", p));
