/** The key lineage of the library, in the browser: the same construction with the browser's own cryptography. */

type Bytes = Uint8Array<ArrayBuffer>;

const KEY_BYTES = 32;
const NONCE_BYTES = 12;
const utf8 = new TextEncoder();

export interface Page {
  id: number;
  sources: number[];
  blob: Bytes;
}

export interface Receipt {
  prev: string;
  pages: number[];
  wraps: [number, number][];
  t: number;
  hash: string;
}

export function hex(bytes: Uint8Array): string {
  return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function random(size: number): Bytes {
  return crypto.getRandomValues(new Uint8Array(size));
}

function xor(a: Bytes, b: Bytes): Bytes {
  return a.map((v, i) => v ^ (b[i] ?? 0));
}

async function subkey(key: Bytes, purpose: string): Promise<Bytes> {
  const mac = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", mac, utf8.encode(purpose)));
}

async function aes(key: Bytes): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", key, "AES-GCM", false, ["encrypt", "decrypt"]);
}

async function encrypt(key: Bytes, data: Bytes, label: string): Promise<Bytes> {
  const iv = random(NONCE_BYTES);
  const spec = { name: "AES-GCM", iv, additionalData: utf8.encode(label) };
  const sealed = new Uint8Array(await crypto.subtle.encrypt(spec, await aes(key), data));
  const out = new Uint8Array(iv.length + sealed.length);
  out.set(iv);
  out.set(sealed, iv.length);
  return out;
}

/** The plaintext, or undefined if the key does not fit. */
async function decrypt(key: Bytes, blob: Bytes, label: string): Promise<Bytes | undefined> {
  const spec = { name: "AES-GCM", iv: blob.slice(0, NONCE_BYTES), additionalData: utf8.encode(label) };
  try {
    return new Uint8Array(await crypto.subtle.decrypt(spec, await aes(key), blob.slice(NONCE_BYTES)));
  } catch {
    return undefined;
  }
}

export class Memory {
  readonly pages = new Map<number, Page>();
  readonly receipts: Receipt[] = [];
  private readonly vault = new Map<number, Bytes>();
  private readonly wraps = new Map<number, Map<number, Bytes>>();
  private next = 1;

  /** Store a text under a new key. With `sources`, the key can only be put together from all of theirs. */
  async write(text: string, sources: number[] = []): Promise<number> {
    const id = this.next++;
    const key = random(KEY_BYTES);
    if (sources.length === 0) this.vault.set(id, key);
    else {
      const wraps = new Map<number, Bytes>();
      let rest = key;
      for (const [i, source] of sources.entries()) {
        const share = i === sources.length - 1 ? rest : random(KEY_BYTES);
        rest = xor(rest, share);
        const sourceKey = await this.keyOf(source);
        if (!sourceKey) throw new Error(`page ${source} cannot be read`);
        wraps.set(source, await encrypt(await subkey(sourceKey, "wrap"), share, `wrap ${id} ${source}`));
      }
      this.wraps.set(id, wraps);
    }
    const blob = await encrypt(await subkey(key, "page"), utf8.encode(text), `page ${id}`);
    this.pages.set(id, { id, sources, blob });
    return id;
  }

  private async keyOf(id: number): Promise<Bytes | undefined> {
    const page = this.pages.get(id);
    if (!page || page.sources.length === 0) return this.vault.get(id);
    let key: Bytes = new Uint8Array(KEY_BYTES);
    for (const source of page.sources) {
      const wrap = this.wraps.get(id)?.get(source);
      const sourceKey = await this.keyOf(source);
      if (!wrap || !sourceKey) return undefined;
      const share = await decrypt(await subkey(sourceKey, "wrap"), wrap, `wrap ${id} ${source}`);
      if (!share) return undefined;
      key = xor(key, share);
    }
    return key;
  }

  /** The text of a page, or undefined when its key is gone. */
  async read(id: number): Promise<string | undefined> {
    const page = this.pages.get(id);
    const key = page && (await this.keyOf(id));
    const data = key && (await decrypt(await subkey(key, "page"), page.blob, `page ${id}`));
    return data && new TextDecoder().decode(data);
  }

  descendants(id: number): number[] {
    const found = new Set([id]);
    for (const page of this.pages.values()) {
      if (page.sources.some((s) => found.has(s))) found.add(page.id);
    }
    found.delete(id);
    return [...found];
  }

  /** Destroy one key. No other page is touched, and still everything derived from this one is lost. */
  async erase(id: number, t: number): Promise<Receipt> {
    this.vault.get(id)?.fill(0);
    this.vault.delete(id);
    const pages = [id, ...this.descendants(id)].sort((a, b) => a - b);
    const wraps: [number, number][] = [];
    for (const [derived, bySource] of this.wraps) {
      for (const source of bySource.keys()) {
        if (pages.includes(derived) || pages.includes(source)) wraps.push([derived, source]);
      }
    }
    for (const [derived] of wraps) this.wraps.delete(derived);
    const prev = this.receipts.at(-1)?.hash ?? "0".repeat(64);
    const data = utf8.encode(prev + JSON.stringify([pages, wraps, t]));
    const hash = hex(new Uint8Array(await crypto.subtle.digest("SHA-256", data)));
    const receipt = { prev, pages, wraps, t, hash };
    this.receipts.push(receipt);
    return receipt;
  }

  /** Try every key that still exists on `id`. Returns how many were tried, or undefined if one fits. */
  async tryAllKeys(id: number): Promise<number | undefined> {
    const page = this.pages.get(id);
    if (!page) return undefined;
    let tried = 0;
    for (const other of this.pages.keys()) {
      const key = await this.keyOf(other);
      if (!key) continue;
      tried++;
      if (await decrypt(await subkey(key, "page"), page.blob, `page ${id}`)) return undefined;
    }
    return tried;
  }
}
