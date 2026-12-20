// India Terminal clock, on Cloudflare Workers (free plan). Two jobs, nothing else:
//  1. every 5 minutes (one cron trigger: */5 * * * *) it starts the GitHub alerts run, on time, at the terminal's pace:
//     every 5 minutes in market hours, every 15 on weekday evenings, every 30 at night and at weekends (IST);
//  2. it receives your Telegram messages (the bot's webhook) and starts a GitHub run that answers at once.
// Settings in Cloudflare (Worker > Settings > Variables and secrets):
//   GH_TOKEN  (secret)  a GitHub fine-grained token for this one repository, permission "Actions: read and write"
//   CHAT_ID   (text)    your Telegram chat id; messages from anyone else are ignored
const REPO = "doshidivyam7-sudo/india-terminal";

async function dispatch(env, inputs) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/alerts.yml/dispatches`, {
    method: "POST",
    headers: { Authorization: `Bearer ${env.GH_TOKEN}`, Accept: "application/vnd.github+json", "User-Agent": "india-terminal-clock" },
    body: JSON.stringify({ ref: "main", inputs }),
  });
  if (r.status !== 204) console.log("GitHub answered", r.status, await r.text());
  return r.status;
}

function due(date) {
  const ist = new Date(date.getTime() + 330 * 60000);
  const day = ist.getUTCDay(), m = ist.getUTCHours() * 60 + ist.getUTCMinutes();
  const weekday = day >= 1 && day <= 5;
  if (weekday && m >= 8 * 60 + 30 && m < 16 * 60 + 30) return true;          // market hours: every 5 minutes
  if (weekday && m >= 16 * 60 + 30 && m < 23 * 60 + 30) return m % 15 < 5;  // weekday evenings: every 15
  return m % 30 < 5;                                                         // nights and weekends: every 30
}

export default {
  async scheduled(event, env, ctx) {
    if (due(new Date(event.scheduledTime))) ctx.waitUntil(dispatch(env, { job: "check" }));
  },
  async fetch(request, env) {
    if (request.method !== "POST") {
      const s = env.GH_TOKEN ? "running" : "missing its GH_TOKEN secret";
      return new Response(`India Terminal clock: ${s}.`);
    }
    const u = await request.json().catch(() => null);
    const msg = u && (u.message || u.edited_message);
    if (msg && msg.text && String(msg.chat && msg.chat.id) === String(env.CHAT_ID)) {
      await dispatch(env, { job: "phone", update: JSON.stringify({ text: msg.text.slice(0, 300), date: msg.date }) });
    }
    return new Response("ok");                    // always ok, so Telegram does not resend
  },
};
