/**
 * Part 2 removed the people-facing company graph, the "To review" queue and
 * the entity panel (docs/company-knowledge-v2.md, "What changes from part
 * 1"). These checks keep them out: the modules are gone, nothing imports
 * them, the client has no calls only they used, and no screen says
 * "Unconfirmed".
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";
import { api } from "../../lib/api/client";

const ROOT = join(__dirname, "..", "..");
const REMOVED = ["GraphTab", "GraphCanvas", "graph-force", "graph-model", "EntityPanel", "ReviewTab", "review-model"];

function sources(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) out.push(...sources(path));
    else if (/\.(ts|tsx)$/.test(name)) out.push(path);
  }
  return out;
}

const appFiles = ["app", "components", "lib"].flatMap((d) => sources(join(ROOT, d)));

describe("the company graph, review queue and entity panel are gone", () => {
  it("has no such modules", () => {
    for (const name of REMOVED) {
      expect(existsSync(join(ROOT, "components", "company", `${name}.tsx`)), name).toBe(false);
      expect(existsSync(join(ROOT, "components", "company", `${name}.ts`)), name).toBe(false);
    }
  });

  it("imports none of them anywhere", () => {
    const pattern = new RegExp(`from ["'][^"']*/(${REMOVED.join("|")})["']`);
    const offenders = [...appFiles, ...sources(join(ROOT, "tests"))].filter((f) => pattern.test(readFileSync(f, "utf8"))).map((f) => relative(ROOT, f));
    expect(offenders).toEqual([]);
  });

  it("has no client calls only they used", () => {
    for (const name of ["companyGraph", "companyEntity", "createCompanyEntity", "patchCompanyEntity", "createCompanyRelation", "patchCompanyRelation", "deleteCompanyRelation", "companyReview", "applyCompanyReview"]) {
      expect(api, name).not.toHaveProperty(name);
    }
  });

  it("no longer depends on d3-force", () => {
    const pkg = JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8"));
    expect(pkg.dependencies ?? {}).not.toHaveProperty("d3-force");
    expect(pkg.devDependencies ?? {}).not.toHaveProperty("@types/d3-force");
    expect(appFiles.filter((f) => readFileSync(f, "utf8").includes("d3-force")).map((f) => relative(ROOT, f))).toEqual([]);
  });

  it("labels nothing Unconfirmed", () => {
    const offenders = appFiles.filter((f) => />\s*Unconfirmed\s*</.test(readFileSync(f, "utf8")) || /["']Unconfirmed["']/.test(readFileSync(f, "utf8"))).map((f) => relative(ROOT, f));
    expect(offenders).toEqual([]);
  });

  it("does not link to the old graph tab", () => {
    // Comments may mention old links (the page explains where they now land); code may not make them.
    const code = (f: string) => readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    const offenders = appFiles.filter((f) => /tab=graph|tab:\s*["']graph["']/.test(code(f))).map((f) => relative(ROOT, f));
    expect(offenders).toEqual([]);
  });
});
