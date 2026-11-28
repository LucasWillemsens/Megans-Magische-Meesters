const navLinks = Array.from(document.querySelectorAll('.dashboardNavLink'));
const sections = Array.from(document.querySelectorAll('.dashboardSection'));

function showSection(sectionId) {
    for (const link of navLinks) {
        link.classList.toggle('active', link.dataset.section === sectionId);
    }
    for (const section of sections) {
        section.classList.toggle('active', section.id === sectionId);
    }
}

if (navLinks.length > 0 && sections.length > 0) {
    document.body.classList.add('dashboardTabsEnabled');

    for (const link of navLinks) {
        link.addEventListener('click', () => {
            showSection(link.dataset.section);
            history.replaceState(null, '', '#' + link.dataset.section);
        });
    }

    const requestedSection = location.hash.slice(1);
    if (sections.some((section) => section.id === requestedSection)) {
        showSection(requestedSection);
    } else {
        showSection(sections[0].id);
    }
}
