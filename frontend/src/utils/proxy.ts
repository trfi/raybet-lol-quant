export type ProxyProtocol = 'socks5' | 'http' | 'https';

export const PROXY_PROTOCOL_OPTIONS: { value: ProxyProtocol; label: string }[] = [
  { value: 'socks5', label: 'SOCKS5' },
  { value: 'http', label: 'HTTP' },
  { value: 'https', label: 'HTTPS' },
];

const SCHEME_RE = /^(socks5h?|https?):\/\//i;

function isValidPort(token: string): boolean {
  if (!/^\d+$/.test(token)) return false;
  const n = Number(token);
  return Number.isInteger(n) && n >= 1 && n <= 65535;
}

function splitFirstThreeColons(value: string): [string, string, string, string] | null {
  const c1 = value.indexOf(':');
  if (c1 < 0) return null;
  const c2 = value.indexOf(':', c1 + 1);
  if (c2 < 0) return null;
  const c3 = value.indexOf(':', c2 + 1);
  if (c3 < 0) return null;
  return [value.slice(0, c1), value.slice(c1 + 1, c2), value.slice(c2 + 1, c3), value.slice(c3 + 1)];
}

export function detectProxyProtocol(entry: string): ProxyProtocol {
  const lower = entry.trim().toLowerCase();
  if (lower.startsWith('socks5://') || lower.startsWith('socks5h://')) return 'socks5';
  if (lower.startsWith('https://')) return 'https';
  return 'http';
}

export interface ProxyDisplayParts {
  type: string;
  hostPort: string;
  username: string | null;
}

export function parseProxyDisplay(entry: string): ProxyDisplayParts {
  const trimmed = entry.trim();
  const schemeMatch = trimmed.match(/^([a-z0-9+.-]+):\/\/(.*)$/i);
  const rawScheme = schemeMatch ? schemeMatch[1].toLowerCase() : 'http';
  const type = rawScheme === 'socks5h' ? 'SOCKS5' : rawScheme.toUpperCase();
  const rest = schemeMatch ? schemeMatch[2] : trimmed;

  const atIdx = rest.lastIndexOf('@');
  if (atIdx >= 0) {
    const auth = rest.slice(0, atIdx);
    const hostPort = rest.slice(atIdx + 1).replace(/\/.*$/, '');
    const colonIdx = auth.indexOf(':');
    const rawUser = colonIdx >= 0 ? auth.slice(0, colonIdx) : auth;
    return {
      type,
      hostPort: hostPort || trimmed,
      username: rawUser ? decodeURIComponentSafe(rawUser) : null,
    };
  }
  return {
    type,
    hostPort: rest.replace(/\/.*$/, '') || trimmed,
    username: null,
  };
}

function decodeURIComponentSafe(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export function normalizeProxyInput(raw: string, defaultProtocol: ProxyProtocol = 'socks5'): string | null {
  const s = raw.trim();
  if (!s || s.startsWith('#')) return null;

  if (SCHEME_RE.test(s)) {
    const rest = s.replace(SCHEME_RE, '');
    if (!rest || /\s/.test(rest)) return null;
    const hostPort = rest.includes('@') ? rest.slice(rest.lastIndexOf('@') + 1) : rest;
    const colonIdx = hostPort.lastIndexOf(':');
    if (colonIdx <= 0) return null;
    const host = hostPort.slice(0, colonIdx);
    const port = hostPort.slice(colonIdx + 1).replace(/\/.*$/, '');
    if (!host || !isValidPort(port)) return null;
    return s;
  }

  if (s.includes('://')) return null;
  if (/\s/.test(s)) return null;

  if (s.includes('@')) {
    const atIdx = s.lastIndexOf('@');
    const hostPort = s.slice(atIdx + 1);
    const colonIdx = hostPort.lastIndexOf(':');
    if (colonIdx <= 0) return null;
    const host = hostPort.slice(0, colonIdx);
    const port = hostPort.slice(colonIdx + 1);
    if (!host || !isValidPort(port)) return null;
    return `${defaultProtocol}://${s}`;
  }

  const four = splitFirstThreeColons(s);
  if (four) {
    const [host, port, user, pass] = four;
    if (host && !host.includes('@') && isValidPort(port)) {
      return `${defaultProtocol}://${encodeURIComponent(user)}:${encodeURIComponent(pass)}@${host}:${Number(port)}`;
    }
    return null;
  }

  const parts = s.split(':');
  if (parts.length === 2 && parts[0] && isValidPort(parts[1])) {
    return `${defaultProtocol}://${parts[0]}:${Number(parts[1])}`;
  }

  return null;
}

export interface ParsedProxyBatch {
  valid: string[];
  invalidLines: { lineNumber: number; text: string }[];
  duplicateCount: number;
}

export function parseProxyBatch(
  raw: string,
  defaultProtocol: ProxyProtocol,
  existingEntries: string[] = [],
): ParsedProxyBatch {
  const existingSet = new Set(existingEntries.map((x) => x.trim()).filter(Boolean));
  const seen = new Set<string>();
  const valid: string[] = [];
  const invalidLines: { lineNumber: number; text: string }[] = [];
  let duplicateCount = 0;

  const lines = raw.split(/\r?\n/);
  lines.forEach((rawLine, idx) => {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith('#')) return;
    const segments = trimmed.split(';').map((seg) => seg.trim()).filter(Boolean);
    for (const seg of segments) {
      if (seg.startsWith('#')) continue;
      const norm = normalizeProxyInput(seg, defaultProtocol);
      if (!norm) {
        invalidLines.push({ lineNumber: idx + 1, text: seg });
        continue;
      }
      if (seen.has(norm) || existingSet.has(norm)) {
        duplicateCount += 1;
        continue;
      }
      seen.add(norm);
      valid.push(norm);
    }
  });

  return { valid, invalidLines, duplicateCount };
}
