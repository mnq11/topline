import { t } from './i18n.js';

export class ApiErr extends Error {
  constructor(status, body) {
    const e = (body && body.error) || {};
    super(e.message || 'error');
    this.status = status; this.code = e.code || 'error'; this.extra = e;
  }
}

async function req(method, path, body, headers) {
  const res = await fetch('/api/v1' + path, {
    method, credentials: 'same-origin',
    headers: Object.assign(body !== undefined ? { 'Content-Type': 'application/json' } : {}, headers || {}),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty */ }
  if (!res.ok) {
    const err = new ApiErr(res.status, data);
    if (res.status === 401 && err.code === 'unauthenticated') window.dispatchEvent(new Event('unauth'));
    throw err;
  }
  return data;
}

export const api = {
  get: p => req('GET', p),
  post: (p, b, h) => req('POST', p, b === undefined ? {} : b, h),
  put: (p, b) => req('PUT', p, b),
  patch: (p, b) => req('PATCH', p, b === undefined ? {} : b),
  del: p => req('DELETE', p),
};

export function errMsg(e) {
  if (!(e instanceof ApiErr)) return t('err.network');
  const k = 'err.' + e.code;
  const m = t(k, e.extra);
  return m !== k ? m : (e.message || t('err.generic'));
}
