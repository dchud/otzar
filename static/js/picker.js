/**
 * The record form's pickers: type, see what there is, choose.
 *
 * A picker holds its choices in `items`, which the form posts as JSON.
 * Languages and roles can only be chosen from their list. For the rest,
 * the list ends with an offer to add what was typed as a new one, which
 * is never picked for the person: it takes a click, or an arrow key and
 * Enter.
 *
 * Loaded without `defer`, so that these functions exist by the time
 * Alpine starts.
 */

/* What the record has now, as the server wrote it into the page. */
function chosenNow(name) {
  return JSON.parse(document.getElementById("chosen").textContent)[name];
}

let keys = 0;
function keyed(item) {
  keys += 1;
  return Object.assign(item, { key: keys });
}

function picker({ items, url, single = false, adds = "" }) {
  items.forEach(keyed);
  // The search to come, and the number of the last one asked for. An
  // answer to any other is out of date.
  let waiting;
  let asking = 0;
  return {
    items,
    query: "",
    offers: [],
    open: false,
    highlight: -1,
    // What was typed when the offers were fetched.
    answers: null,
    failed: false,
    left: false,

    get typed() {
      return this.query.trim();
    },

    holds(offer) {
      return this.items.some((item) =>
        offer.value === null
          ? item.label === offer.label
          : item.value === offer.value,
      );
    },

    close() {
      clearTimeout(waiting);
      asking += 1;
      this.open = false;
    },

    typing() {
      clearTimeout(waiting);
      asking += 1;
      waiting = setTimeout(() => this.search(), 150);
    },

    async search() {
      clearTimeout(waiting);
      asking += 1;
      const mine = asking;
      const asked = this.typed;
      let found;
      try {
        const response = await fetch(url + "?q=" + encodeURIComponent(asked));
        if (!response.ok) throw new Error(response.status);
        found = await response.json();
      } catch {
        if (mine !== asking) return;
        this.failed = true;
        this.offers = [];
        return;
      }
      if (mine !== asking) return;
      this.failed = false;
      this.answers = asked;
      this.offers = found.results.filter((offer) => !this.holds(offer));
      this.highlight = asked && this.offers.length ? 0 : -1;
      if (adds && asked && !found.exact) {
        const added = { value: null, label: asked, romanized: "", roles: [] };
        if (!this.holds(added)) this.offers.push(added);
      }
      this.open = true;
    },

    focused() {
      this.left = false;
      this.search();
    },

    leave(event) {
      if (event.currentTarget.contains(event.relatedTarget)) return;
      this.close();
      this.left = Boolean(this.typed);
    },

    move(step) {
      if (!this.open) {
        this.search();
        return;
      }
      const last = this.offers.length - 1;
      this.highlight = Math.min(Math.max(this.highlight + step, 0), last);
      this.$nextTick(() =>
        document
          .getElementById(this.$id("option", this.highlight))
          ?.scrollIntoView({ block: "nearest" }),
      );
    },

    async enter() {
      // Enter can come before the answer to the last letter does, and
      // must not choose from the answer before it.
      if (this.answers !== this.typed) await this.search();
      if (this.open) this.choose(this.offers[this.highlight]);
    },

    choose(offer) {
      if (!offer) return;
      if (single) this.items.splice(0, this.items.length);
      this.items.push(keyed({ ...offer }));
      this.query = "";
      this.offers = [];
      this.answers = null;
      this.left = false;
      this.close();
    },

    remove(index) {
      this.items.splice(index, 1);
      // The button that had the focus is gone. The box would bring up a
      // phone's keyboard, so the picker as a whole takes it.
      this.$root.tabIndex = -1;
      this.$root.focus({ preventScroll: true });
    },

    get hint() {
      if (!this.items.length) {
        return adds ? "Type to find or add one" : "Type to search";
      }
      return single ? "Type to change it" : "Add another";
    },

    /* Why the form cannot be saved yet, or nothing. */
    get unfinished() {
      if (!this.typed) return "";
      return adds
        ? "Choose from the list, add it as new, or clear this box."
        : "Choose from the list, or clear this box.";
    },
  };
}

/* The people on a record, each with their roles. */
function people(items, url) {
  const all = picker({ items, url, adds: "person" });
  all.moveUp = function (index) {
    const [person] = this.items.splice(index, 1);
    this.items.splice(index - 1, 0, person);
  };
  return all;
}
