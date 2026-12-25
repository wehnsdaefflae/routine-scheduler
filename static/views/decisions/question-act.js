// One act on one decision, as the request it is: every card of this page posts through here.

import { api } from "/static/data/api.js";

/** POST `/api/questions/{qid}/{verb}`; resolves the reply, rejects as api() does. */
export const postAct = (q, verb, body = {}) =>
  api(`/api/questions/${encodeURIComponent(q.qid)}/${verb}`, { method: "POST", body });
