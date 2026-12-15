/**
 * A small server-sent events (SSE) parser for the AG-UI stream.
 *
 * Feed it text chunks as they arrive from the network with `push`; it returns
 * the `data` payload of every event completed by that chunk. Events are
 * separated by a blank line. Lines may end in `\n`, `\r\n` or `\r`, and a
 * chunk may stop anywhere, even in the middle of a line ending. Several
 * `data:` lines in one event are joined with `\n`, as the SSE standard says.
 * Comment lines (starting with `:`) and other fields (`event:`, `id:`,
 * `retry:`) are ignored, because the AG-UI events carry their type in the
 * JSON payload.
 */
export class SseParser {
  private buffer = "";
  private dataLines: string[] = [];

  /** Add a chunk of text and return the data of each event it completes. */
  push(chunk: string): string[] {
    this.buffer += chunk;
    const out: string[] = [];
    let start = 0;
    for (let i = 0; i < this.buffer.length; i++) {
      const ch = this.buffer[i];
      if (ch !== "\n" && ch !== "\r") continue;
      if (ch === "\r") {
        // A "\r" at the very end may be the first half of "\r\n": wait for more.
        if (i === this.buffer.length - 1) break;
        this.handleLine(this.buffer.slice(start, i), out);
        if (this.buffer[i + 1] === "\n") i++;
      } else {
        this.handleLine(this.buffer.slice(start, i), out);
      }
      start = i + 1;
    }
    this.buffer = this.buffer.slice(start);
    return out;
  }

  /** Finish the stream: return the data of an event left without its blank line. */
  end(): string[] {
    const out: string[] = [];
    if (this.buffer.length > 0) {
      const rest = this.buffer.endsWith("\r") ? this.buffer.slice(0, -1) : this.buffer;
      this.buffer = "";
      this.handleLine(rest, out);
    }
    this.flush(out);
    return out;
  }

  private handleLine(line: string, out: string[]): void {
    if (line === "") {
      this.flush(out);
      return;
    }
    if (line.startsWith(":")) return; // comment / keep-alive
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    if (field !== "data") return;
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    this.dataLines.push(value);
  }

  private flush(out: string[]): void {
    if (this.dataLines.length === 0) return;
    out.push(this.dataLines.join("\n"));
    this.dataLines = [];
  }
}
