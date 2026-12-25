// Timing and choice behind her body (docs/designs/coco-reactivity.md), used by avatar.js. Pure: no DOM, three.js,
// clock or Math.random, so it can be tested without a model. Times are seconds, rng is () => 0..1.

export const REACT_DELAY = [0.3, 0.8];   // Half a beat behind
const REACT_GAP = 12, REACT_CLIP_GAP = 60;
const TALK_FIRST = [0.4, 1], TALK_GAP = [5, 9];
export const LISTEN_GAP = 8;
const EYES_LAG = 0.22;            // Seconds after her head starts turning that her eyes follow
const HEAD_OMEGA = 4.5, EYE_OMEGA = 5, EYE_CLIP_OMEGA = 9;   // Eyes arrive last; a clip's authored eye windows stay quick
export const ACCENT_OUT = 0.5;
export const POINT_GAZE_LAG = 0.3;

export const range = (rng, [a, b]) => a + rng() * (b - a);

// One shuffle bag per key: every item once before any repeats, never the same one twice running
export function createPicker(rng) {
  const bags = {}, lastOf = {};
  function peek(list, key) {
    if (!list || !list.length) return null;
    if (list.length === 1) return list[0];
    let bag = bags[key];
    if (!bag || !bag.length) {
      bag = list.slice();
      for (let i = bag.length - 1; i > 0; i--) {
        const j = Math.floor(rng() * (i + 1));
        [bag[i], bag[j]] = [bag[j], bag[i]];
      }
      if (bag[bag.length - 1] === lastOf[key]) [bag[0], bag[bag.length - 1]] = [bag[bag.length - 1], bag[0]];
      bags[key] = bag;
    }
    return bag[bag.length - 1];
  }
  function take(list, key) {
    const item = peek(list, key);
    if (item !== null && list.length > 1) lastOf[key] = bags[key].pop();
    return item;
  }
  return { peek, take };
}

// Name hints for "react - *.fbx" clips, per emotion (speech/emotion.py, plus annoyed for a failed tool)
export const REACT_HINTS = {
  sarcastic: ["sarcastically", "whatever"],
  amused: ["dry chuckle"],
  dismissive: ["dismissively", "annoyed"],
  relieved: ["sighing in relief"],
  greet: ["brief nod greet"],
  curious: ["curious tilt"],
  annoyed: ["annoyed", "sighing in relief"],
};
const named = (c, words) => { const n = c.name.toLowerCase(); return words.some(w => n.includes(w)); };
export const reactClips = (clips, emotion) => (clips || []).filter(c => named(c, REACT_HINTS[emotion] || []));

// At most one reaction per REACT_GAP, the same clip not twice in REACT_CLIP_GAP; refused ones are dropped
export function createReactGate(rng) {
  const picker = createPicker(rng), used = new Map();   // Clip name -> when accepted (emotions share clips)
  let last = -Infinity;
  return {
    ask(emotion, clips, now) {
      const at = now + range(rng, REACT_DELAY);
      if (at - last < REACT_GAP) return null;
      const list = reactClips(clips, emotion), key = `react:${emotion}`, clip = picker.peek(list, key);
      if (!clip || at - (used.get(clip.name) ?? -Infinity) < REACT_CLIP_GAP) return null;
      picker.take(list, key);
      last = at; used.set(clip.name, at);
      return { clip, at };
    },
  };
}

// When the next talk gesture may start. lastEnd: the previous gesture's planned end
export const nextTalk = (t, lastEnd, rng) => Math.max(t + range(rng, TALK_FIRST), lastEnd + range(rng, TALK_GAP));

// Seated loops she can rest in, and the ones for talking while seated
const NOT_RESTING = ["to standing", "to sitting", "talking", "swinging"];
export const seatedClips = clips => (clips || []).filter(c => !named(c, NOT_RESTING));
// Only "Another Person 2" faces you: the unnumbered one turns her side-on
export const seatedTalkClips = clips => (clips || []).filter(c => named(c, ["talking to another person 2"]));

// Critically damped spring (implicit Euler, stable at any dt): eases out, never overshoots. omega: speed.
export function spring(s, goal, omega, dt) {
  const f = 1 + 2 * dt * omega, oo = omega * omega, hoo = dt * oo, hhoo = dt * hoo, inv = 1 / (f + hhoo);
  const x = (f * s.x + dt * s.v + hhoo * goal) * inv;
  s.v = (s.v + hoo * (goal - s.x)) * inv;
  s.x = x;
  return x;
}

// Head and eyes toward a goal: her head leads, her eyes follow a beat later. step() allocates nothing.
export function createGaze() {
  const goal = { x: 0, y: 0 }, eyeGoal = { x: 0, y: 0 };
  let lagFrom = 0, lagging = false;
  return {
    goal, head: { x: { x: 0, v: 0 }, y: { x: 0, v: 0 } }, eyes: { x: { x: 0, v: 0 }, y: { x: 0, v: 0 } },
    changedAt: 0,
    look(x, y, t) {
      if (Math.abs(goal.x - x) + Math.abs(goal.y - y) > 0.02) {
        this.changedAt = t;
        if (!lagging) { lagging = true; lagFrom = t; }   // Not restarted, or a moving mouse would freeze her eyes
      }
      goal.x = x; goal.y = y;
    },
    // clipEyes: {x, y} a fidget wants her eyes on, or null. fast: such a clip is playing
    step(t, d, clipEyes, fast) {
      if (!lagging || t - lagFrom > EYES_LAG) { eyeGoal.x = goal.x; eyeGoal.y = goal.y; lagging = false; }
      if (clipEyes) { eyeGoal.x = clipEyes.x; eyeGoal.y = clipEyes.y; }
      const omega = fast ? EYE_CLIP_OMEGA : EYE_OMEGA;
      spring(this.head.x, goal.x, HEAD_OMEGA, d); spring(this.head.y, goal.y, HEAD_OMEGA, d);
      spring(this.eyes.x, eyeGoal.x, omega, d); spring(this.eyes.y, eyeGoal.y, omega, d);
    },
  };
}
