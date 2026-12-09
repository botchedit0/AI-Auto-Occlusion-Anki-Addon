(() => {
    "use strict";
    if (window.SmartOcclusion) return;

    const studyPrompts = [
        ["Medical student · USMLE Step 1", "I am a medical student studying for USMLE Step 1. Hide the mechanism, pathway step, or distinguishing finding this slide tests. Keep the clues visible and add a brief Step 1 pearl to its matching card when useful."],
        ["Medical student · USMLE Step 2 CK", "I am a medical student studying for USMLE Step 2 CK. Keep the clinical vignette and decision-making clues visible. Hide the diagnosis, next best test, or next step in management supported by the slide. Test one decision per card."],
        ["Student · Course exam", "I am a student preparing for a course exam. Use the slide’s terminology. Hide key terms, definitions, or steps my instructor could ask me to recall. Leave enough context to answer each card."],
        ["Beginner · Learn a new topic", "I am trying to learn this topic for the first time. Start with the main ideas. Hide one essential term or relationship per card and suggest a short plain-language explanation for each answer."],
        ["Visual learner · Diagram labels", "I am trying to learn the labels on this diagram. Hide each structure’s name while keeping the structure, pointer, and nearby landmarks visible. Group repeated labels for the same structure."],
    ];

    let nextRequest = 0;

    function element(tag, text) {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function button(text, action) {
        const node = element("button", text);
        node.type = "button";
        node.addEventListener("click", action);
        return node;
    }

    async function selectHideAll() {
        const mode = document.querySelector(".top-tool-bar-container .dropdown-tool-mode");
        const menu = mode?.closest(".floating-reference")?.nextElementSibling;
        if (!menu?.classList.contains("floating")) {
            throw new Error("Could not find the native Image Occlusion mode control.");
        }
        if (!menu.classList.contains("show")) {
            mode.click();
            // Anki mounts the localized options after opening the menu.
            await new Promise(resolve => setTimeout(resolve, 0));
        }
        const options = menu.querySelectorAll(".dropdown-item");
        if (options.length !== 2) {
            if (menu.classList.contains("show")) mode.click();
            throw new Error("Could not select Hide All, Guess One.");
        }

        // Anki's native menu lists Hide All, Guess One first. Synthetic clicks
        // can change the setting without triggering the native popup dismissal.
        options[0].click();
        await Promise.resolve();
        if (menu.classList.contains("show")) mode.click();
    }

    let current;
    let serial = 0;
    const identity = new WeakMap();
    const groupIds = new WeakMap();

    function bridge(command) {
        return new Promise((resolve, reject) => {
            const deadline = setTimeout(() => reject(new Error("Anki did not respond.")), 10000);
            pycmd(command, value => {
                clearTimeout(deadline);
                if (value?.error) reject(new Error(value.error));
                else resolve(value);
            });
        });
    }

    function keyFor(object) {
        if (!identity.has(object)) identity.set(object, "native-" + (++serial));
        return identity.get(object);
    }

    function currentImage() {
        return document.getElementById("image");
    }

    function isCurrent(s) {
        return s === current && currentImage() === s.image && s.image.isConnected
            && s.image.src === s.src && globalThis.canvas === s.canvas
            && globalThis.maskEditor === s.editor && globalThis.getNoteId?.() === s.noteId;
    }

    function snapshot(s) {
        const objects = s.canvas.getObjects().filter(o => o.id !== "boundingBox"
            && o.fill !== "transparent" && o.width >= 5 && o.height >= 5
            && ["rect", "group", "ellipse", "polygon", "i-text"].includes(o.type));
        const shapeGroups = s.editor.getShapes();
        if (objects.length !== shapeGroups.length) throw new Error("Could not match the native mask layout.");
        const masks = [], groups = new Map();
        objects.forEach((object, i) => {
            const shapes = [shapeGroups[i]].flat();
            const children = object.type === "group" ? object.getObjects() : [object];
            if (children.length !== shapes.length) throw new Error("Nested native groups require manual editing.");
            const ordinal = shapes[0].ordinal;
            const group = groupIds.get(object) || (ordinal > 0 ? "card-" + ordinal : "group-" + keyFor(object));
            if (groups.has(group)) throw new Error("A native card appears in multiple canvas groups. Use manual editing.");
            groups.set(group, {object, ordinal});
            const locked = children.some((o,j) => o.type !== "rect" || shapes[j].angle
                || shapes[j].ordinal === 0 || shapes[j].left < 0 || shapes[j].top < 0)
                || Boolean(object.angle);
            shapes.forEach((shape,j) => {
                const mask = {id:keyFor(children[j]), group, locked,
                    box:[shape.left, shape.top, shape.width ?? 2 * (shape.rx || 0),
                         shape.height ?? 2 * (shape.ry || 0)]};
                if (shape.fill) mask.fill = shape.fill;
                if (locked) {
                    mask.native = Object.fromEntries(Object.entries(shape).filter(([k]) => k !== "id"));
                    mask.type = children[j].type;
                }
                masks.push(mask);
            });
        });
        return {masks, groups};
    }

    function same(a, b) {
        return JSON.stringify(a) === JSON.stringify(b);
    }

    function buckets(masks) {
        const groups = new Map();
        for (const mask of masks) {
            if (!groups.has(mask.group)) groups.set(mask.group, []);
            groups.get(mask.group).push(mask);
        }
        return groups;
    }

    function assertFresh(s) {
        if (!isCurrent(s) || !same(snapshot(s).masks, s.baseline.masks)) {
            throw new Error("The image or native masks changed. Close and reopen Smart Occlusion.");
        }
    }

    function editRectangle(s, region, mask) {
        region.style.cursor = "move";
        region.style.touchAction = "none";
        const handle = element("i");
        handle.setAttribute("aria-label", "Resize rectangle");
        handle.style.cssText = "position:absolute;right:0;bottom:0;width:10px;height:10px;background:#765;cursor:nwse-resize";
        region.append(handle);
        region.onpointerdown = event => {
            if (event.button !== 0 || s.applying || s.pending) return;
            event.preventDefault();
            region.setPointerCapture(event.pointerId);
            const area = s.figure.getBoundingClientRect();
            const [x,y,w,h] = mask.box;
            const startX = event.clientX, startY = event.clientY;
            const resize = event.target === handle;
            let box = mask.box;
            const clamp = (value,min,max) => Math.min(max,Math.max(min,value));
            region.onpointermove = move => {
                const dx = (move.clientX - startX)/area.width, dy = (move.clientY - startY)/area.height;
                box = resize ? [x,y,clamp(w+dx,0.005,1-x),clamp(h+dy,0.005,1-y)]
                    : [clamp(x+dx,0,1-w),clamp(y+dy,0,1-h),w,h];
                const [left,top,width,height] = box;
                Object.assign(region.style, {left:left*100+"%",top:top*100+"%",width:width*100+"%",height:height*100+"%"});
            };
            region.onpointercancel = () => render(s);
            region.onpointerup = () => {
                if (!same(box, mask.box)) {
                    s.proposals.push({before:s.draft, notes:[], historyLength:s.history.length});
                    s.draft = s.draft.map(m => m.id === mask.id ? {...m, box} : m);
                    s.status.textContent = "Rectangle adjusted. Select Accept Changes to apply it to the editor.";
                }
                render(s);
            };
        };
    }

    function cardNumbers(s, masks) {
        // Anki assigns unsaved manual answer groups the first free positive ordinal.
        const numbers = new Map();
        const used = new Set();
        for (const [id, g] of s.baseline.groups) {
            if (Number.isInteger(g.ordinal)) {
                numbers.set(id, g.ordinal);
                used.add(g.ordinal);
            } else if (g.object.type === "i-text") {
                numbers.set(id, 0);
            }
        }
        let free = 1;
        for (const id of s.baseline.groups.keys()) {
            if (numbers.has(id)) continue;
            while (used.has(free)) free++;
            numbers.set(id, free);
            used.add(free++);
        }
        let next = Math.max(0, ...used, ...s.info.reserved);
        for (const m of masks) {
            if (!numbers.has(m.group)) numbers.set(m.group, ++next);
        }
        return numbers;
    }

    function maskLocations(masks, numbers) {
        const locations = new Map();
        for (const [group, members] of buckets(masks)) {
            const card = numbers.get(group);
            if (card) members.forEach((m, index) => locations.set(m.id, {card, index, count:members.length}));
        }
        return locations;
    }

    function maskHue(card) {
        // A golden-angle step separates neighboring cards without a fixed palette limit.
        return Math.round(((card - 1) * 137.508 + 42) % 360);
    }

    function nativeFill(s, mask, card) {
        if (mask.locked || !card) return mask.fill;
        if (s.info.groupColors !== false) return `hsl(${maskHue(card)},85%,66%)`;
        return /^hsl\(\d{1,3},85%,66%\)$/.test(mask.fill) ? undefined : mask.fill;
    }

    function maskLabel(location) {
        if (location.count === 1) return String(location.card);
        let suffix = "";
        for (let index = location.index + 1; index > 0; index = Math.floor((index - 1) / 26)) {
            suffix = String.fromCharCode(97 + (index - 1) % 26) + suffix;
        }
        return location.card + suffix;
    }

    function renderSelection(s, numbers, locations, busy) {
        s.maskList.replaceChildren();
        for (const [group, members] of buckets(s.draft)) {
            const card = numbers.get(group);
            if (!card) continue;
            const row = element("div");
            const choices = members.filter(mask => !mask.locked);
            const checkbox = (title, masks) => {
                const label = element("label");
                label.style.display = "block";
                const input = element("input");
                input.type = "checkbox";
                const count = masks.filter(mask => !s.excluded.has(mask.id)).length;
                input.checked = count === masks.length;
                input.indeterminate = count > 0 && count < masks.length;
                input.disabled = busy || masks.length === 0;
                input.onchange = () => {
                    for (const mask of masks) {
                        if (input.checked) s.excluded.delete(mask.id);
                        else s.excluded.add(mask.id);
                    }
                    render(s);
                    s.maskList.querySelector(`[data-mask-choice="${input.dataset.maskChoice}"]`)?.focus();
                };
                input.dataset.maskChoice = title.split(" ")[1];
                label.append(input, document.createTextNode(" " + title));
                return label;
            };
            row.append(checkbox("Card " + card + (choices.length ? "" : " · Protected"), choices));
            if (members.length > 1) {
                const children = element("div");
                children.style.marginInlineStart = "1.5em";
                for (const mask of choices) {
                    children.append(checkbox("Mask " + maskLabel(locations.get(mask.id)), [mask]));
                }
                row.append(children);
            }
            s.maskList.append(row);
        }
    }

    function render(s) {
        const busy = Boolean(s.pending || s.applying);
        s.run.disabled = busy;
        s.modify.disabled = busy || !s.draft.length;
        s.cancel.disabled = !s.pending;

        s.undo.disabled = busy || (!s.proposals.length && !s.applied);
        s.close.disabled = Boolean(s.applying);
        s.input.disabled = busy;
        s.preset.disabled = busy;
        s.settings.disabled = busy;
        for (const old of s.figure.querySelectorAll("span")) old.remove();
        const numbers = cardNumbers(s, s.draft);
        const locations = maskLocations(s.draft, numbers);
        s.apply.disabled = busy || (!s.proposals.length && !s.draft.some(mask =>
            s.excluded.has(mask.id) || nativeFill(s, mask, numbers.get(mask.group)) !== mask.fill));
        renderSelection(s, numbers, locations, busy);
        for (const mask of s.draft) {
            const location = locations.get(mask.id);
            if (!location) continue;
            const region = element("span");
            const concept = s.proposals.flatMap(p => p.notes).find(n => locations.get(n.mask_id)?.card === location.card)?.topic || mask.group;
            region.title = "Card " + location.card + " · " + concept + " · " + mask.id;
            const badge = element("b", maskLabel(location));
            badge.style.cssText = "position:absolute;left:0;top:0;background:#332b17;color:white;padding:0 3px;font: bold 11px sans-serif;pointer-events:none";
            const hue = maskHue(location.card);
            const colored = s.info?.groupColors !== false;
            if (colored) badge.style.backgroundColor = `hsl(${hue}, 54%, 20%)`;
            region.append(badge);
            const [x,y,w,h] = mask.box;
            Object.assign(region.style, {position:"absolute", boxSizing:"border-box", border:"1px solid #64521f",
                borderColor:colored ? `hsl(${hue}, 70%, 28%)` : "#64521f",
                background:colored ? `hsla(${hue}, 85%, 66%, .76)` : "rgba(255,209,75,.72)", left:x*100+"%", top:y*100+"%", width:w*100+"%", height:h*100+"%"});
            if (s.excluded.has(mask.id)) region.style.opacity = ".28";
            if (!busy && !mask.locked && !s.excluded.has(mask.id)) editRectangle(s, region, mask);
            s.figure.append(region);
        }
        s.education.textContent = "";
        const notes = s.proposals.flatMap(p => p.notes);
        if (notes.some(n => locations.has(n.mask_id))) {
            s.education.append(element("h3", "Select explanations for Back Extra"));
        }
        for (const kind of ["Corrections", "Study pearls", "Explanations"]) {
            const section = notes.filter(n => n.kind === kind && locations.has(n.mask_id));
            if (section.length) s.education.append(element("h4", kind));
            for (const entry of section) {
                const row = element("label");
                row.style.display = "block";
                const check = element("input");
                check.type = "checkbox";
                check.checked = entry.approved;
                check.onchange = () => { entry.approved = check.checked; };
                row.append(check, document.createTextNode(" Card " + locations.get(entry.mask_id).card + " · " + entry.topic + " — " + entry.text));
                s.education.append(row);
            }
        }
    }

    async function connection(s) {
        s.info = await bridge("smartOcclusionInfo");
        s.status.textContent = s.info.model && s.info.connected !== false ? s.info.provider + " · " + s.info.model
            : "Open Settings to connect a provider and choose a vision model.";
    }

    function cancel(s) {
        if (!s.pending) return;
        pycmd("smartOcclusionCancel:" + s.pending.id);
        s.status.textContent = "Cancelling request…";
        s.pending.cancelled = true;
        s.cancel.disabled = true;
    }

    function run(s) {
        try {
            assertFresh(s);
            if (!s.info.model || s.info.connected === false) throw new Error("Open Settings and choose a vision model.");
            const instruction = s.input.value.trim();
            if (!instruction) throw new Error("Enter an instruction for this image.");
            pycmd("smartOcclusionSavePrompt:" + instruction);
            const bitmap = element("canvas");
            bitmap.width = s.image.naturalWidth;
            bitmap.height = s.image.naturalHeight;
            bitmap.getContext("2d").drawImage(s.image, 0, 0);
            const id = Date.now().toString(36) + "-" + (++nextRequest).toString(36);
            s.pending = {id, instruction};
            s.status.textContent = "Analyzing image…";
            render(s);
            pycmd("smartOcclusion:" + id + ":" + JSON.stringify({imageData:bitmap.toDataURL("image/png"),
                masks:s.draft, cardNumbers:Object.fromEntries(cardNumbers(s, s.draft)), history:s.history.slice(-24), instruction}));
        } catch (e) { s.pending = null; s.status.textContent = e.message; render(s); }
    }

    function receive(result) {
        const s = current;
        if (!s?.pending || s.pending.id !== result.requestId) return;
        const pending = s.pending;
        s.pending = null;
        if (!isCurrent(s)) return;
        try {
            assertFresh(s);
            if (pending.cancelled) throw new Error("Analysis cancelled.");
            if (result.error) throw new Error(result.error);
            const notes = [
                ...result.corrections.map(c => ({...c, approved:Boolean(s.info.autoCorrections), kind:"Corrections", text:"Correction: " + c.correction + " (Slide: " + c.original + ")"})),
                ...result.pearls.map(p => ({...p, approved:Boolean(s.info.autoPearls), kind:"Study pearls", text:"Study pearl: " + p.text})),
                ...result.extra.map(e => ({...e, approved:false, kind:"Explanations"})),
            ];
            s.proposals.push({before:s.draft, notes, historyLength:s.history.length});
            s.draft = result.masks;
            s.maskPicker.open = true;
            s.history.push({instruction:pending.instruction, operations:result.changes,
                noteSuggestions:notes.map(({mask_id, topic, text}) => ({mask_id, topic, text}))});
            s.input.value = "";
            s.preset.value = "";
            s.customPrompt = "";
            s.status.textContent = result.changes.length + " proposed edits · "
                + new Set(s.draft.filter(m => !m.locked).map(m => m.group)).size + " editable card groups";
        } catch (e) { s.status.textContent = e.message; }
        render(s);
    }

    async function extra(s, payload) {
        if (!payload) return null;
        await globalThis.saveNow();
        assertFresh(s);
        const meta = s.info.modern ? {info:globalThis.getNoteInfo()} : {noteId:String(s.noteId)};
        return bridge("smartOcclusionExtra:" + JSON.stringify({...meta, ...payload}));
    }

    function fields(s, pairs) {
        if (s.info.modern || globalThis.setFields.length >= 2) {
            globalThis.setFields(pairs.map(p => p[0]), pairs.map(p => p[1]));
        } else globalThis.setFields(pairs);
    }

    async function apply(s) {
        assertFresh(s);
        s.info = await bridge("smartOcclusionInfo");
        assertFresh(s);
        const ordinals = cardNumbers(s, s.draft);
        const selected = s.draft.filter(mask => !s.excluded.has(mask.id)).map(mask => {
            const fill = nativeFill(s, mask, ordinals.get(mask.group));
            if (fill === mask.fill) return mask;
            const updated = {...mask};
            if (fill === undefined) delete updated.fill;
            else updated.fill = fill;
            return updated;
        });
        const from = buckets(s.baseline.masks), to = buckets(selected);
        const lost = [...from.keys()].filter(k => !to.has(k)
            || !from.get(k).some(old => to.get(k).some(m => m.id === old.id)));
        if (s.info.saved && from.size && !to.size)
            throw new Error("This edit would remove every mask from a saved note. Keep a card group or cancel.");
        if (s.info.saved && lost.length && !confirm("Removing or combining these card groups may retire "
            + "existing cards and affect access to their review history: " + lost.join(", ") + ". Apply anyway?")) return;
        const targets = maskLocations(selected, ordinals);
        const lines = s.proposals.flatMap(p => p.notes).filter(n => n.approved && targets.has(n.mask_id))
            .map(n => {
                const {card, index} = targets.get(n.mask_id);
                return {card, index, text:n.text, topic:n.topic};
            });
        const moves = [];
        for (const [id, old] of maskLocations(s.baseline.masks, ordinals)) {
            const dest = targets.get(id);
            if (!dest || old.card !== dest.card || old.index !== dest.index) {
                moves.push({from:[old.card, old.index], to:dest ? [dest.card, dest.index] : null});
            }
        }
        const changed = [...new Set([...from.keys(), ...to.keys()])].filter(k => !same(from.get(k), to.get(k)));
        if (!changed.length && !lines.length) throw new Error("No mask edits or approved explanations to apply.");
        const prepared = await extra(s, lines.length || moves.length ? {lines, moves} : null);
        const updates = prepared?.unchanged ? null : prepared;
        assertFresh(s);
        const bounding = s.canvas.getObjects().find(o => o.id === "boundingBox" || o.fill === "transparent");
        if (!bounding) throw new Error("Cannot locate native image bounds.");
        const pinned = [];
        const original = s.canvas.getObjects().slice();
        if (!s.info.saved && !from.size && changed.length) await selectHideAll();
        assertFresh(s);
        try {
            s.canvas.discardActiveObject();
            // Pin implicit ordinals before regrouping, so Anki cannot reassign an unchanged card.
            for (const [id, g] of s.baseline.groups) {
                if (g.ordinal != null || changed.includes(id) || !ordinals.get(id)) continue;
                const objects = g.object.type === "group" ? g.object.getObjects() : [g.object];
                for (const o of objects) {
                    pinned.push([o,o.ordinal]);
                    o.ordinal = ordinals.get(id);
                }
            }
            for (const id of changed) {
                if (from.has(id)) s.canvas.remove(s.baseline.groups.get(id).object);
                const group = to.get(id);
                if (!group) continue;
                const ordinal = ordinals.get(id);
                const shapes = group.map(m => {
                    const [left,top,width,height] = m.box;
                    return new s.editor.Rectangle({left,top,width,height,ordinal,fill:m.fill});
                });
                if (shapes.length === 1) s.editor.addShape(bounding, shapes[0]);
                else s.editor.addShapeGroup(bounding, shapes);
                const objects = s.canvas.getObjects();
                const object = objects[objects.length - 1];
                groupIds.set(object, id);
                const children = shapes.length === 1 ? [object] : object.getObjects();
                children.forEach((o,i) => identity.set(o, group[i].id));
            }
            const result = snapshot(s);
            if (result.masks.length !== selected.length) throw new Error("Some masks were too small for the native editor.");
            if (updates) fields(s, updates.fields);
            s.editor.redraw();
            globalThis.saveOcclusions();
            await globalThis.saveNow();
            s.applied = {original, pinned, undoExtra:updates?.undo, historyLength:s.proposals[0]?.historyLength ?? s.history.length};
            s.baseline = snapshot(s);
            s.draft = s.baseline.masks;
            s.proposals = [];
            s.excluded.clear();
            s.status.textContent = "Applied to the native editor.";
        } catch (error) {
            for (const [o, value] of pinned) o.ordinal = value;
            restore(s, original);
            if (updates) {
                const pairs = updates.fields.map(([k,v]) => [k,v]);
                pairs[updates.index][1] = updates.undo[0];
                fields(s, pairs);
            }
            globalThis.saveOcclusions();
            await globalThis.saveNow();
            throw error;
        }
    }

    function restore(s, objects) {
        const currentObjects = s.canvas.getObjects().slice();
        for (const o of currentObjects) if (!objects.includes(o)) s.canvas.remove(o);
        objects.forEach((o,i) => {
            if (!currentObjects.includes(o)) s.canvas.insertAt(o, i, false);
        });
        s.editor.redraw();
    }

    async function undo(s) {
        assertFresh(s);
        if (s.proposals.length) {
            const removed = s.proposals.pop();
            s.history.length = removed.historyLength;
            s.draft = removed.before;
        } else if (s.applied) {
            if (s.info.saved && !confirm("Undo these native edits? Any newly generated cards may be retired.")) return;
            const record = s.applied;
            const updates = await extra(s, record.undoExtra ? {undo:record.undoExtra} : null);
            assertFresh(s);
            for (const [o, value] of record.pinned) o.ordinal = value;
            restore(s, record.original);
            if (updates) fields(s, updates.fields);
            globalThis.saveOcclusions();
            await globalThis.saveNow();
            s.baseline = snapshot(s);
            s.draft = s.baseline.masks;
            s.excluded.clear();
            s.history.length = record.historyLength;
            s.applied = null;
        }
        s.status.textContent = "Undid the last AI change.";
    }

    async function commit(s, action) {
        s.applying = true;
        render(s);
        try { await action(s); } catch (e) { s.status.textContent = e.message; }
        finally { s.applying = false; render(s); }
    }

    function showPanel(s) {
        s.dialog.showModal();
        pycmd("smartOcclusionPanelOpen");
    }

    function dismissPanel(s) {
        if (s.dialog.open) {
            s.dialog.close();
            pycmd("smartOcclusionPanelClosed");
        }
    }

    async function openPanel() {
        const image = currentImage();
        if (!image?.complete || !image.naturalWidth || !globalThis.maskEditor) {
            alert("Load an image in Anki’s Image Occlusion editor first."); return;
        }
        if (current && isCurrent(current)) {
            if (!current.dialog.open) {
                const fresh = snapshot(current);
                if (!same(fresh.masks, current.baseline.masks)) {
                    current.baseline = fresh; current.draft = fresh.masks;
                    current.applied = null; current.proposals = []; current.excluded.clear();
                }
                await connection(current);
                render(current); showPanel(current);
            }
            return;
        }
        if (current) resetImage();
        const s = {image, src:image.src, canvas:globalThis.canvas, editor:globalThis.maskEditor,
            noteId:globalThis.getNoteId?.(), history:[], proposals:[], excluded:new Set()};
        current = s;
        s.dialog = element("dialog");
        s.dialog.setAttribute("aria-label", "Smart Occlusion");
        s.dialog.className = "smart-occlusion-panel";
        const style = element("style", `
            dialog.smart-occlusion-panel {
                box-sizing:border-box; width:92vw; height:90vh; max-width:96vw; max-height:96vh;
                overflow:auto; overscroll-behavior:contain; color-scheme:dark; accent-color:#d6afff;
                background:#1b1120; color:#f8edf8; border:1px solid #614466; border-radius:14px;
                padding:clamp(12px, 2vw, 28px); box-shadow:0 16px 56px #100914aa;
            }
            .smart-occlusion-panel::backdrop { background:#100914b3; }
            .smart-occlusion-panel header, .smart-occlusion-panel footer, .smart-occlusion-panel .request-actions {
                display:flex; align-items:center; flex-wrap:wrap; gap:8px;
            }
            .smart-occlusion-panel header { justify-content:space-between; }
            .smart-occlusion-panel h2 { margin:0; font-size:1.4rem; color:inherit; }
            .smart-occlusion-panel [role=status] { color:#decadf; margin:8px 0 16px; }
            .smart-occlusion-panel h3 { font-size:1rem; color:inherit; margin:16px 0 6px; }
            .smart-occlusion-panel select, .smart-occlusion-panel textarea {
                box-sizing:border-box; width:100%; margin:0 0 8px; padding:10px; color:#f8edf8;
                background:#2b1b31; border:1px solid #906c98; border-radius:7px; font:inherit;
            }
            .smart-occlusion-panel button {
                color:#f8edf8; background:#402c47; border:1px solid #87678e;
                border-radius:7px; padding:6px 12px; font:inherit; cursor:pointer;
            }
            .smart-occlusion-panel button.cancel { background:#ffaecb; color:#381325; }
            .smart-occlusion-panel button.accept { background:#d6afff; color:#2e153f; }
            .smart-occlusion-panel button.finish { background:#a1e5b9; color:#12371f; }
            .smart-occlusion-panel button:enabled:hover { filter:brightness(1.12); }
            .smart-occlusion-panel button:disabled { opacity:.48; cursor:default; }
            .smart-occlusion-panel :focus-visible { outline:2px solid #fff0fa; outline-offset:2px; }
            .smart-occlusion-panel footer {
                position:sticky; bottom:0; justify-content:flex-end; padding:10px 0;
                margin-top:12px; background:#1b1120; border-top:1px solid #614466; z-index:1;
            }
        `);
        // Anki's toolbar uses window-level wheel events to pan or zoom the canvas.
        s.dialog.addEventListener("wheel", event => {
            event.stopPropagation();
            if (!event.deltaY || event.ctrlKey || event.shiftKey) return;
            const input = event.target.closest?.("textarea");
            const canScrollInput = input && (event.deltaY < 0 ? input.scrollTop > 0
                : input.scrollTop + input.clientHeight < input.scrollHeight - 1);
            const target = canScrollInput ? input : s.dialog;
            const unit = event.deltaMode === 1 ? parseFloat(getComputedStyle(target).fontSize)
                : event.deltaMode === 2 ? target.clientHeight : 1;
            event.preventDefault();
            target.scrollTop += event.deltaY * unit;
        }, {passive:false});
        s.baseline = snapshot(s);
        s.draft = s.baseline.masks;
        s.figure = element("div");
        s.figure.style.cssText = "position:relative;width:fit-content;max-width:100%;margin:auto";
        const img = element("img"); img.src = s.src; img.alt = "Proposed occlusions";
        img.style.cssText = "max-width:100%;max-height:60vh;display:block";
        s.figure.append(img);
        s.input = element("textarea");
        s.input.maxLength = 4000;
        s.input.setAttribute("aria-label","Instructions for this image");
        s.input.id = "smart-occlusion-instructions";
        s.preset = element("select");
        s.preset.id = "smart-occlusion-preset";
        s.preset.add(new Option("Custom prompt", ""));
        for (const [name, prompt] of studyPrompts) s.preset.add(new Option(name, prompt));
        s.input.value = s.preset.value = studyPrompts[0][1];
        s.customPrompt = "";
        s.preset.onchange = () => {
            s.input.value = s.preset.value || s.customPrompt;
            pycmd("smartOcclusionSavePrompt:" + s.input.value.trim());
        };
        s.input.onchange = () => pycmd("smartOcclusionSavePrompt:" + s.input.value.trim());
        s.input.oninput = () => {
            s.preset.value = "";
            s.customPrompt = s.input.value;
        };
        s.input.placeholder = "For example, keep the structures visible and hide only their labels.";
        s.status = element("p"); s.status.setAttribute("role","status");
        s.education = element("div");
        s.education.className = "smart-explanations";
        s.settings = button("Settings", async () => {
            const previous = s.info;
            await new Promise(resolve => pycmd("smartOcclusionSettings", resolve));
            await connection(s);
            for (const note of s.proposals.flatMap(proposal => proposal.notes)) {
                const setting = {"Corrections":"autoCorrections", "Study pearls":"autoPearls"}[note.kind];
                if (setting && Boolean(previous[setting]) !== Boolean(s.info[setting])) {
                    note.approved = Boolean(s.info[setting]);
                }
            }
            render(s);
        });
        s.run = button("Analyze Image", () => run(s));
        s.maskPicker = element("details");
        s.maskList = element("div");
        s.maskPicker.append(element("summary", "Choose masks to save"), s.maskList);
        s.modify = button("Modify Existing Masks", () => {
            s.maskPicker.open = !s.maskPicker.open;
            if (s.maskPicker.open) s.maskPicker.scrollIntoView({block:"nearest"});
        });
        s.cancel = button("Cancel request", () => cancel(s));
        s.apply = button("Accept Changes", () => commit(s, apply));
        s.undo = button("Undo AI Changes", () => commit(s, undo));
        s.close = button("Ready/Finish", () => dismissPanel(s));
        s.cancel.className = "cancel";
        s.apply.className = "accept";
        s.close.className = "finish";
        s.close.title = "Return to the Anki editor";
        const header = element("header");
        header.append(element("h2", "Smart Occlusion"), s.settings);
        const presetLabel = element("label", "Study goal");
        presetLabel.htmlFor = s.preset.id;
        const instructions = element("label", "Instructions for this image");
        instructions.htmlFor = s.input.id;
        const heading = element("h3");
        heading.append(instructions);
        const requests = element("div");
        requests.className = "request-actions";
        requests.append(s.run, s.modify, s.cancel);
        const footer = element("footer");
        footer.append(s.undo, s.apply, s.close);
        s.dialog.append(style, header, s.status, s.figure, presetLabel, s.preset, heading, s.input, requests,
            s.maskPicker, s.education, footer);
        s.dialog.oncancel = event => {
            event.preventDefault();
            if (!s.applying) dismissPanel(s);
        };
        s.dialog.onclose = () => { if (s.pending) cancel(s); };
        document.body.append(s.dialog);
        await connection(s);
        if (isCurrent(s)) {
            if (s.info.lastPrompt) {
                s.input.value = s.info.lastPrompt;
                s.preset.value = s.info.lastPrompt;
                if (!s.preset.value) s.customPrompt = s.info.lastPrompt;
            }
            render(s);
            showPanel(s);
        }
    }

    function addButtons(container) {
        const smart = button("Smart Occlusion", () => openPanel().catch(e => alert(e.message)));
        smart.className = "top-tool-icon-button";
        smart.style.cssText = "width:auto;white-space:nowrap";
        container.append(smart);
    }

    function resetImage() {
        if (current) {
            cancel(current);
            dismissPanel(current);
            current.dialog.remove();
            current = null;
        }
    }
    window.SmartOcclusion = {addButtons, receive, resetImage};
})();
