import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { findingCitation, type RaisedBeforeCitation, type RequirementCitation } from "../../components/company/citation-model";
import { CompanyCitationSections, raisedBeforeWords, RaisedBeforeList, RequirementList } from "../../components/company/CompanyCitations";
import type { FindingCompanyCitation } from "../../lib/api/types";

function html(node: ReactNode): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderToStaticMarkup(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

/** The text a person sees, without tags and with the quotes as typed. */
function text(markup: string): string {
  return markup
    .replace(/<[^>]+>/g, " ")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();
}

const raised: FindingCompanyCitation = {
  source_kind: "review_comment",
  comment_id: "c7",
  document_id: "d9",
  file_name: "certifier-review-3-ridge-lane.pdf",
  page: 3,
  sheet_number: "A-501",
  project_name: "3 Ridge Lane",
  reviewer: "Sample Building Surveying (made-up)",
  reviewer_role: "certifier",
  text: "W5 not shown in window schedule. Provide schedule entry.",
  pattern_id: "p1",
  pattern_title: "Window and door tags missing from the schedule",
};

const requirement: FindingCompanyCitation = {
  source_kind: "company_document",
  document_id: "req",
  document: "certifier-documentation-requirements.pdf",
  page: 2,
  line: 14,
  quote: "All window and door tags shall appear in the schedules.",
  label: "Certifier requirements, item 4.2",
  // Part 1 fields the API may still send; nothing shows them.
  ...({ status: "proposed", confirmed: false } as object),
};

describe("Raised before on issue cards and in the chat", () => {
  it("writes the comment, who wrote it (role and name) and where (project and sheet)", () => {
    const c = findingCitation(raised) as RaisedBeforeCitation;
    expect(raisedBeforeWords(c)).toEqual({
      text: "W5 not shown in window schedule. Provide schedule entry.",
      who: "Certifier, Sample Building Surveying (made-up)",
      where: "Review of 3 Ridge Lane, A-501",
    });
  });

  it("renders the comment in quotes as a button that shows the markup", () => {
    const out = html(<RaisedBeforeList citations={[findingCitation(raised) as RaisedBeforeCitation]} onOpen={() => {}} />);
    expect(text(out)).toContain("“W5 not shown in window schedule. Provide schedule entry.”");
    expect(text(out)).toContain("Certifier, Sample Building Surveying (made-up)");
    expect(text(out)).toContain("Review of 3 Ridge Lane, A-501");
    expect(out).toMatch(/<button[^>]*aria-label="Certifier, Sample Building Surveying \(made-up\) wrote: W5 not shown[^"]*Show the markup\."/);
    // The reviewer's red pen.
    expect(out).toContain("border-markup");
  });

  it("does not offer to open a comment it cannot find", () => {
    const out = html(<RaisedBeforeList citations={[{ ...(findingCitation(raised) as RaisedBeforeCitation), commentId: null }]} onOpen={() => {}} />);
    expect(out).not.toContain("<button");
  });

  it("shows two at first, with a button for the rest", () => {
    const list = ["a", "b", "c"].map((id) => ({ ...(findingCitation(raised) as RaisedBeforeCitation), commentId: id }));
    const out = text(html(<RaisedBeforeList citations={list} onOpen={() => {}} max={2} />));
    expect(out).toContain("Show 1 more");
  });
});

describe("requirement citations", () => {
  it("renders the quote and where it comes from, with nothing about confirmation", () => {
    const out = html(<RequirementList citations={[findingCitation(requirement) as RequirementCitation]} onRead={() => {}} />);
    expect(text(out)).toContain("“All window and door tags shall appear in the schedules.”");
    expect(text(out)).toContain("Certifier requirements, item 4.2");
    expect(out).toContain("Read it in the source");
    expect(text(out)).not.toMatch(/unconfirmed/i);
  });
});

describe("both sections together", () => {
  it("puts RAISED BEFORE above REQUIREMENTS and leaves out an empty one", () => {
    const both = text(html(<CompanyCitationSections citations={[findingCitation(requirement), findingCitation(raised)]} />));
    expect(both.indexOf("Raised before")).toBeGreaterThan(-1);
    expect(both.indexOf("Raised before")).toBeLessThan(both.indexOf("Requirements"));

    const onlyRaised = text(html(<CompanyCitationSections citations={[findingCitation(raised)]} />));
    expect(onlyRaised).toContain("Raised before");
    expect(onlyRaised).not.toContain("Requirements");

    expect(html(<CompanyCitationSections citations={[]} />)).toBe("");
  });
});
