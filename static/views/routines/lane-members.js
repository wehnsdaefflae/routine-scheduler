// A lane's member list as it is changed: always sent WHOLE, because the store replaces it.

import { api } from "/static/data/api.js";

/** Store `slugs`, in fire order, as the members of lane `id`. */
export const saveMembers = (id, slugs) => api(`/api/lanes/${id}`, { method: "PATCH",
  body: { members: slugs.map((slug) => ({ slug })) } });

/** `slugs` with `slug` moved to just before — or, with `after`, just behind — `target`. */
export function movedMember(slugs, slug, target, after) {
  const order = slugs.filter((s) => s !== slug);
  order.splice(order.indexOf(target) + (after ? 1 : 0), 0, slug);
  return order;
}
