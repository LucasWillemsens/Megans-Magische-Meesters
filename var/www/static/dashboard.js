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

const treeToggles = Array.from(document.querySelectorAll('.dashboardTreeToggle'));
const treeDetails = Array.from(document.querySelectorAll('.dashboardTree details:not(.dashboardFileEdit)'));

for (const button of treeToggles) {
    button.addEventListener('click', () => {
        const open = button.dataset.treeAction === 'expand';
        for (const details of treeDetails) {
            details.open = open;
        }
    });
}

const fileEdits = Array.from(document.querySelectorAll('.dashboardFileEdit'));

for (const edit of fileEdits) {
    edit.addEventListener('toggle', () => {
        if (edit.open) {
            edit.querySelector('textarea').focus();
        }
    });
}

const candidateForms = Array.from(document.querySelectorAll('.dashboardCandidateForm'));
let draggedCandidate = null;

for (const form of candidateForms) {
    const list = form.querySelector('.dashboardCandidateList');
    for (const item of Array.from(list.children)) {
        item.addEventListener('dragstart', (event) => {
            draggedCandidate = item;
            event.dataTransfer.setData('text/plain', item.dataset.candidateIndex);
        });
        item.addEventListener('dragend', () => {
            draggedCandidate = null;
        });
        item.addEventListener('dragover', (event) => {
            if (draggedCandidate === null || draggedCandidate === item) {
                return;
            }
            event.preventDefault();
            const itemBox = item.getBoundingClientRect();
            const dropEarlier = event.clientY < itemBox.top + itemBox.height / 2;
            list.insertBefore(draggedCandidate, dropEarlier ? item : item.nextSibling);
        });
    }
    form.addEventListener('submit', () => {
        form.querySelector('input[name="order"]').value = Array.from(list.children)
            .map((item) => item.dataset.candidateIndex)
            .join(',');
    });
}
