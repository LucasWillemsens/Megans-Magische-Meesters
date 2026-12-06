const captureForm = document.querySelector("form.userIdeaForm");

if (captureForm) {
    captureForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const pageHtml = captureForm.elements.html;
        try {
            const response = await fetch(window.location.href);
            pageHtml.value = response.ok ? await response.text() : "";
        } catch (error) {
            pageHtml.value = "";
        }
        captureForm.submit();
    });
}
