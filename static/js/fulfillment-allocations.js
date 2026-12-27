/* Progressive enhancement only; the server still parses and validates the textarea. */
document.querySelectorAll("[data-allocation-helper]").forEach(helper => {
    const line = helper.querySelector("[data-line]");
    const amount = helper.querySelector("[data-quantity]");
    const status = helper.querySelector("[data-helper-status]");
    const target = helper.closest("fieldset").querySelector("textarea");
    helper.hidden = false;
    helper.querySelector("[data-add-allocation]").addEventListener("click", () => {
        if (!line.value) { line.focus(); return; }
        const unit = line.selectedOptions[0].dataset.unit;
        const valid = unit === "piece" ? /^\d+$/.test(amount.value) : /^\d+(?:\.\d{1,3})?$/.test(amount.value);
        if (!valid || Number(amount.value) <= 0) {
            status.textContent = unit === "piece" ? "Enter a positive whole piece count." : "Enter a positive quantity with up to three decimal places.";
            amount.focus(); return;
        }
        const next = [target.value.trim(), line.value + "," + amount.value].filter(Boolean).join("\n");
        if (next.length > target.maxLength) { status.textContent = "Allocation list is full."; target.focus(); return; }
        target.value = next;
        status.textContent = "Allocation added. Review the complete original-line quantities before recording.";
        line.value = ""; amount.value = ""; line.focus();
    });
});
