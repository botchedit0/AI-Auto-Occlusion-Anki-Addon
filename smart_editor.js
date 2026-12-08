(() => {
    "use strict";
    if (window.SmartOcclusion) return;

    let pending;
    let preview;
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

    function addButtons(container) {
        const smart = button("Smart Occlusion", () => analyze(smart));
        smart.className = "top-tool-icon-button";
        smart.style.width = "auto";
        smart.style.whiteSpace = "nowrap";
        const settings = button("⚙", () => pycmd("smartOcclusionSettings"));
        settings.className = "top-tool-icon-button";
        settings.title = "Smart Occlusion settings";
        settings.setAttribute("aria-label", settings.title);
        container.append(smart, settings);
    }

    function currentImage() {
        return document.getElementById("image");
    }

    function sameImage(request) {
        return currentImage() === request.image && request.image.src === request.src
            && globalThis.canvas === request.canvas && globalThis.maskEditor === request.editor
            && request.image.isConnected;
    }

    function analyze(trigger) {
        if (pending || preview) return;
        const image = currentImage();
        if (!image?.complete || !image.naturalWidth || !globalThis.maskEditor || !globalThis.canvas) {
            alert("Load a screenshot in Anki’s Image Occlusion editor first.");
            return;
        }

        const bitmap = element("canvas");
        bitmap.width = image.naturalWidth;
        bitmap.height = image.naturalHeight;
        try {
            bitmap.getContext("2d").drawImage(image, 0, 0);
            const imageData = bitmap.toDataURL("image/png");
            const id = Date.now().toString(36) + "-" + (++nextRequest).toString(36);
            pending = {
                id, image, src: image.src, canvas: globalThis.canvas, editor: globalThis.maskEditor,
                trigger, imageData,
                timeout: setTimeout(() => receive({requestId: id, error: "Analysis timed out."}), 45000),
            };
            trigger.disabled = true;
            trigger.textContent = "Analyzing…";
            pycmd("smartOcclusion:" + id + ":" + JSON.stringify({imageData}));
        } catch {
            if (pending) {
                receive({requestId: pending.id, error: "Could not read the screenshot."});
            } else {
                alert("Could not read the screenshot.");
            }
        }
    }

    function receive(result) {
        if (!pending || pending.id !== result.requestId) return;
        const request = pending;
        pending = undefined;
        clearTimeout(request.timeout);
        request.trigger.disabled = false;
        request.trigger.textContent = "Smart Occlusion";
        if (!sameImage(request)) return;
        if (result.error) {
            alert(result.error);
            return;
        }
        if (result.width !== request.image.naturalWidth || result.height !== request.image.naturalHeight) {
            alert("The screenshot dimensions changed. Run Smart Occlusion again.");
            return;
        }
        showPreview(request, result);
    }

    function choice(text, checked) {
        const label = element("label");
        const input = element("input");
        input.type = "checkbox";
        input.checked = checked;
        label.append(input, document.createTextNode(" " + text));
        return {label, input};
    }

    function overlaps(a, b) {
        return a.left < b.left + b.width && a.left + a.width > b.left
            && a.top < b.top + b.height && a.top + a.height > b.top;
    }

    function education(concept) {
        const fields = [
            ["Step 1 pearl", concept.pearl], ["Testing trap", concept.trap],
            ["Comparison", concept.comparison], ["Mnemonic", concept.mnemonic],
        ];
        return fields.filter(([, text]) => text).map(([name, text]) => name + ": " + text);
    }

    function showPreview(request, result) {
        const dialog = element("dialog");
        preview = dialog;
        dialog.setAttribute("aria-label", "Smart Occlusion preview");
        dialog.style.cssText = "width:min(740px,90vw);max-height:85vh;overflow:auto;"
            + "background:var(--canvas,Canvas);color:var(--fg,CanvasText);border:1px solid currentColor;";
        dialog.append(element("h2", "Smart Occlusion preview"), element("p",
            "Local mock. Review the masks and approve any corrections you want in Back Extra."));
        const figure = element("div");
        figure.style.cssText = "position:relative;";
        const image = element("img");
        image.src = request.imageData;
        image.alt = "Screenshot with proposed masks";
        image.style.cssText = "display:block;width:100%;";
        figure.append(image);
        dialog.append(figure);

        const existing = request.editor.getShapes().flat();
        const concepts = result.concepts.map(concept => {
            const masks = concept.masks.map(mask => ({
                left: mask.left / result.width, top: mask.top / result.height,
                width: mask.width / result.width, height: mask.height / result.height,
            }));
            const blocked = masks.some(mask => existing.some(shape => overlaps(mask, shape)));
            const {label, input} = choice(concept.label + (blocked ? " (overlaps an existing mask)" : ""), !blocked);
            input.disabled = blocked;
            const row = element("div");
            row.append(label);
            for (const line of education(concept)) row.append(element("div", line));
            dialog.append(row);

            for (const mask of masks) {
                const box = element("span");
                box.style.cssText = "position:absolute;box-sizing:border-box;background:#ffdd54;"
                    + "border:1px solid #75621a;pointer-events:none;";
                for (const [property, fraction] of Object.entries(mask)) {
                    box.style[property] = fraction * 100 + "%";
                }
                box.hidden = !input.checked;
                input.addEventListener("change", () => { box.hidden = !input.checked; });
                figure.append(box);
            }
            return {concept, masks, input};
        });
        if (!concepts.length) dialog.append(element("p", "The mock found no candidate masks."));

        const corrections = result.corrections.map(correction => {
            const row = element("div");
            const {label, input} = choice("Approve correction", false);
            row.append(element("p", "Slide: " + correction.original),
                element("p", "Correction: " + correction.correction), label);
            dialog.append(row);
            return {correction, input};
        });

        function dismiss() {
            dialog.close();
            dialog.remove();
            if (preview === dialog) preview = undefined;
        }

        const status = element("p");
        status.setAttribute("role", "status");
        const apply = button("Apply to editor", async () => {
            const selected = concepts.filter(entry => entry.input.checked);
            const approved = corrections.filter(entry => entry.input.checked).map(entry => entry.correction);
            apply.disabled = true;
            cancel.disabled = true;
            try {
                await applyPreview(request, selected, approved);
                dismiss();
            } catch (error) {
                status.textContent = error.message;
                apply.disabled = false;
                cancel.disabled = false;
            }
        });
        const cancel = button("Cancel", dismiss);
        dialog.append(status, cancel, apply);
        dialog.addEventListener("cancel", event => {
            if (apply.disabled) event.preventDefault();
        });
        dialog.addEventListener("close", dismiss);
        document.body.append(dialog);
        dialog.showModal();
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

    async function applyPreview(request, selected, approved) {
        if (!sameImage(request)) throw new Error("The image changed. Run Smart Occlusion again.");
        if (!selected.length && !approved.length) throw new Error("Select a mask or approve a correction.");
        const {canvas, editor} = request;
        const existing = editor.getShapes();
        if (!selected.length && !existing.length) {
            throw new Error("Select at least one mask before adding a correction to this note.");
        }
        if (selected.some(({masks}) => masks.some(mask => existing.flat().some(shape => overlaps(mask, shape))))) {
            throw new Error("A selected mask now overlaps an existing mask. Run Smart Occlusion again.");
        }
        const bounding = canvas.getObjects().find(object => object.id === "boundingBox");
        if (!bounding || typeof editor.addShapeGroup !== "function") {
            throw new Error("This Anki editor does not expose native grouped masks.");
        }

        const extraLines = selected.flatMap(({concept}) => {
            const lines = education(concept);
            return lines.length ? [concept.label, ...lines] : [];
        });
        for (const correction of approved) {
            extraLines.push("Correction: " + correction.correction + " (Slide: " + correction.original + ")");
        }
        if (typeof globalThis.saveOcclusions !== "function" || typeof globalThis.saveNow !== "function") {
            throw new Error("This Anki editor does not expose native field synchronization.");
        }
        globalThis.saveNow();
        let fields;
        if (extraLines.length) {
            if (typeof globalThis.setFields !== "function" || typeof globalThis.getNoteId !== "function") {
                throw new Error("Could not find Anki’s Back Extra field.");
            }
            const payload = JSON.stringify({lines: extraLines, noteId: String(globalThis.getNoteId())});
            const result = await new Promise((resolve, reject) => {
                const timeout = setTimeout(() => reject(new Error("Back Extra request timed out.")), 5000);
                pycmd("smartOcclusionExtra:" + payload, result => {
                    clearTimeout(timeout);
                    resolve(result);
                });
            });
            if (!result?.fields) throw new Error(result?.error || "Could not update Back Extra.");
            fields = result.fields;
        }
        if (!sameImage(request)) throw new Error("The image changed. Run Smart Occlusion again.");
        await selectHideAll();
        if (!sameImage(request)) throw new Error("The image changed. Run Smart Occlusion again.");
        const original = new Set(canvas.getObjects());
        try {
            for (const {masks} of selected) {
                const shapes = masks.map(mask => new editor.Rectangle(mask));
                if (shapes.length === 1) editor.addShape(bounding, shapes[0]);
                else editor.addShapeGroup(bounding, shapes);
            }
            editor.redraw();
            if (fields) {
                globalThis.setFields(fields);
                globalThis.saveNow();
            }
            // Native addShape/addShapeGroup do not dispatch the desktop save event.
            globalThis.saveOcclusions();
            globalThis.saveNow();
        } catch (error) {
            for (const object of canvas.getObjects()) {
                if (!original.has(object)) canvas.remove(object);
            }
            editor.redraw();
            throw error;
        }
    }

    window.SmartOcclusion = {addButtons, receive};
})();
