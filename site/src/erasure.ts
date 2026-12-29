import { hex, Memory } from "./lineage";

type Need = <T extends Element>(selector: string) => T;

const STORY: Record<string, string[]> = {
  Ana: ["Ana is allergic to walnuts.", "Ana moved to Porto.", "Ana met Bo at the old library."],
  Bo: ["Bo repaired the blue bike.", "Bo plays the violin on Fridays."],
};

interface Card {
  id: number;
  title: string;
}

/** Four real layers: memories, one summary per person, and an overview, each encrypted in this page. */
export async function erasureDemo(need: Need): Promise<void> {
  const host = need<HTMLElement>("#erasure");
  const status = need<HTMLElement>("#erasure-status");
  const sleep = need<HTMLButtonElement>("#erasure-sleep");
  const again = need<HTMLButtonElement>("#erasure-reset");
  let memory = new Memory();
  let facts: Card[] = [];
  let summaries: Card[] = [];
  let step = 0;

  const summarise = async () => {
    summaries = [];
    for (const name of Object.keys(STORY)) {
      const lines: string[] = [];
      const sources: number[] = [];
      for (const card of facts.filter((c) => c.title === name)) {
        const text = await memory.read(card.id);
        if (text === undefined) continue;
        lines.push(text);
        sources.push(card.id);
      }
      if (sources.length > 0) {
        summaries.push({ id: await memory.write(lines.join(" "), sources), title: `Summary: ${name}` });
      }
    }
    if (summaries.length < 2) return;
    const parts = await Promise.all(summaries.map((s) => memory.read(s.id)));
    const text = parts.map((p) => p?.split(". ")[0]?.replace(/\.?$/, ".")).join(" ");
    const sources = summaries.map((s) => s.id);
    summaries.push({ id: await memory.write(text, sources), title: "Overview" });
  };

  const show = async (card: Card, erasable: boolean): Promise<HTMLElement> => {
    const text = await memory.read(card.id);
    const node = document.createElement("article");
    node.className = "sealed";
    node.dataset.state = text === undefined ? "gone" : "open";
    const head = document.createElement("h4");
    head.textContent = `${card.title} · page ${card.id}`;
    const body = document.createElement("p");
    body.textContent = text ?? hex(memory.pages.get(card.id)?.blob ?? new Uint8Array()).slice(0, 96);
    node.append(head, body);
    if (erasable && text !== undefined) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Erase";
      button.setAttribute("aria-label", `Erase: ${text}`);
      button.addEventListener("click", () => void erase(card.id));
      node.append(button);
    }
    return node;
  };

  const draw = async () => {
    const columns = [
      { name: "Memories, one key each", cards: facts, erasable: true },
      { name: "Derived, no key of their own", cards: summaries, erasable: false },
    ];
    const nodes = await Promise.all(
      columns.map(async ({ name, cards, erasable }) => {
        const column = document.createElement("div");
        const title = document.createElement("h3");
        title.textContent = name;
        column.append(title, ...(await Promise.all(cards.map((c) => show(c, erasable)))));
        return column;
      }),
    );
    host.replaceChildren(...nodes);
    const states = await Promise.all(summaries.map((s) => memory.read(s.id)));
    sleep.disabled = states.every((s) => s !== undefined);
  };

  const erase = async (id: number) => {
    const receipt = await memory.erase(id, ++step);
    const tried = await Promise.all(receipt.pages.map((p) => memory.tryAllKeys(p)));
    const lost = receipt.pages.length - 1;
    await draw();
    status.textContent = tried.includes(undefined)
      ? "Something is wrong: a key still opens an erased page."
      : `One key destroyed. ${lost} derived page${lost === 1 ? "" : "s"} became unreadable with it, and none of the ${tried[0]} remaining keys opens any of them. Receipt ${receipt.hash.slice(0, 16)}…`;
    host.dataset.erased = String(step);
  };

  const reset = async () => {
    memory = new Memory();
    facts = [];
    step = 0;
    for (const [name, texts] of Object.entries(STORY)) {
      for (const text of texts) facts.push({ id: await memory.write(text), title: name });
    }
    await summarise();
    await draw();
    status.textContent = "Everything is readable. Erase a memory and watch what depends on it.";
    host.dataset.erased = "0";
  };

  sleep.addEventListener("click", async () => {
    await summarise();
    await draw();
    status.textContent = "Slept: new summaries, written from the memories that are left.";
  });
  again.addEventListener("click", () => void reset());
  await reset();
}
