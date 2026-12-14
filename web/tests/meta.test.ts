import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { joinMeta } from "../lib/meta";

const html = (parts: Parameters<typeof joinMeta>[0]) => renderToStaticMarkup(createElement("p", null, joinMeta(parts)));

describe("joinMeta", () => {
  it("puts the separator dot between parts and keeps a plain middle dot inside it", () => {
    expect(html(["a", "b", "c"])).toBe('<p>a <span class="sep-dot">·</span> b <span class="sep-dot">·</span> c</p>');
  });
  it("skips empty parts, so no dot is left dangling", () => {
    expect(html([null, "a", false, "", "b"])).toBe('<p>a <span class="sep-dot">·</span> b</p>');
    expect(html(["only"])).toBe("<p>only</p>");
    expect(html([])).toBe("<p></p>");
  });
  it("keeps element parts", () => {
    expect(html([createElement("b", null, "x"), "y"])).toBe('<p><b>x</b> <span class="sep-dot">·</span> y</p>');
  });
});

describe("sign-off", () => {
  it("motto.json names the current motto, in Latin, with a single entry for it", async () => {
    const motto = (await import("../ds/components/sign-off/motto.json")).default;
    const cur = motto.mottos.filter((m) => m.id === motto.current);
    expect(cur).toHaveLength(1);
    expect(cur[0].text).toBe("dum spiro spero");
  });
});
