import { expect, it } from "vitest";
import { Memory } from "../src/lineage";

async function family() {
  const memory = new Memory();
  const [a, b, c] = [await memory.write("a"), await memory.write("b"), await memory.write("c")];
  const ab = await memory.write("ab", [a, b]);
  const cc = await memory.write("cc", [c]);
  const top = await memory.write("top", [ab, cc]);
  return { memory, a, b, c, ab, cc, top };
}

it("reads back every layer", async () => {
  const { memory, a, ab, top } = await family();
  expect(await memory.read(a)).toBe("a");
  expect(await memory.read(ab)).toBe("ab");
  expect(await memory.read(top)).toBe("top");
});

it("loses exactly what was derived from an erased page", async () => {
  const { memory, a, b, c, ab, cc, top } = await family();
  const receipt = await memory.erase(a, 1);
  expect(receipt.pages).toEqual([a, ab, top]);
  for (const id of [a, ab, top]) {
    expect(await memory.read(id)).toBeUndefined();
    expect(await memory.tryAllKeys(id)).toBe(3);
  }
  for (const id of [b, c, cc]) expect(await memory.read(id)).toBeDefined();
  expect(await memory.tryAllKeys(b)).toBeUndefined();
  await expect(memory.write("x", [a])).rejects.toThrow("cannot be read");
});

it("chains its receipts", async () => {
  const { memory, a, c } = await family();
  const first = await memory.erase(a, 1);
  const second = await memory.erase(c, 2);
  expect(first.prev).toBe("0".repeat(64));
  expect(second.prev).toBe(first.hash);
  expect(second.hash).toMatch(/^[0-9a-f]{64}$/);
});
