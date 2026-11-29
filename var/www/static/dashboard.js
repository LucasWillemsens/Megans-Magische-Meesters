const navLinks = Array.from(document.querySelectorAll('.dashboardNavLink'));
const overviewModes = Array.from(document.querySelectorAll('.dashboardModeSummary'));
const overviewLinks = Array.from(document.querySelectorAll('.dashboardModeLink'));
const overviewGoals = Array.from(document.querySelectorAll('.dashboardModeGoal'));
const sections = Array.from(document.querySelectorAll('.dashboardSection'));
let mindmapEnsureLayout = null;
let mindmapOpenGoal = null;

function ensureMindmapLayout() {
    if (mindmapEnsureLayout !== null) {
        mindmapEnsureLayout();
    }
}

function showSection(sectionId) {
    for (const link of navLinks) {
        link.classList.toggle('active', link.dataset.section === sectionId);
    }
    for (const section of sections) {
        section.classList.toggle('active', section.id === sectionId);
    }
    if (sectionId === 'mindmap') {
        ensureMindmapLayout();
    }
}

function navigateTo(sectionId) {
    showSection(sectionId);
    history.replaceState(null, '', '#' + sectionId);
}

if (navLinks.length > 0 && sections.length > 0) {
    document.body.classList.add('dashboardTabsEnabled');

    for (const link of navLinks) {
        link.addEventListener('click', () => navigateTo(link.dataset.section));
    }

    for (const link of overviewLinks) {
        link.addEventListener('click', (event) => {
            event.stopPropagation();
            navigateTo(link.dataset.section);
        });
    }

    for (const goal of overviewGoals) {
        goal.addEventListener('click', (event) => {
            event.stopPropagation();
            navigateTo('mindmap');
            if (mindmapOpenGoal !== null) {
                mindmapOpenGoal(goal.dataset.goalPath);
            }
        });
    }

    for (const mode of overviewModes) {
        mode.addEventListener('click', () => navigateTo(mode.dataset.section));
    }

    const requestedSection = location.hash.slice(1);
    if (sections.some((section) => section.id === requestedSection)) {
        showSection(requestedSection);
    } else {
        showSection(sections[0].id);
    }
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

const priorityForms = Array.from(document.querySelectorAll('.dashboardPriorityForm'));

for (const form of priorityForms) {
    const toggle = form.querySelector('.dashboardPriorityToggle');
    toggle.addEventListener('change', () => {
        form.querySelector('input[name="mark"]').value = toggle.checked ? 'true' : 'false';
        form.submit();
    });
}

const mindmap = document.getElementById('dashboardMindmap');

if (mindmap) {
    const LEVEL_GAP = 56;
    const SIBLING_GAP = 10;
    const mindmapEdges = document.querySelector('.dashboardMindmapEdges');
    const mindmapNodes = [];
    const nodeByPath = new Map();
    const nodeParents = new Map();
    const nodeChildren = new Map();

    function collectMindmapNodes(container, parentPath) {
        for (const element of container.children) {
            if (!element.classList.contains('dashboardMindmapNode')) {
                continue;
            }
            const path = element.dataset.path;
            mindmapNodes.push(element);
            nodeByPath.set(path, element);
            nodeParents.set(path, parentPath);
            nodeChildren.set(path, []);
            if (parentPath !== null) {
                nodeChildren.get(parentPath).push(element);
            }
            const childrenContainer = element.querySelector(':scope > .dashboardMindmapChildren');
            if (childrenContainer !== null) {
                collectMindmapNodes(childrenContainer, path);
            }
        }
    }
    collectMindmapNodes(mindmap, null);
    const nodeDepths = new Map();
    for (const node of mindmapNodes) {
        const parent = nodeParents.get(node.dataset.path);
        nodeDepths.set(node.dataset.path, parent === null ? 0 : nodeDepths.get(parent) + 1);
    }
    for (const node of mindmapNodes) {
        mindmap.appendChild(node);
    }
    let mindmapLaidOut = false;
    let draggedGoal = null;
    let lastGoalDragAt = 0;

    mindmapEnsureLayout = () => {
        if (mindmapLaidOut) {
            return;
        }
        mindmapLaidOut = true;
        layoutMindmap();
    };

    mindmapOpenGoal = openGoalDetail;

    function nodesUnderParent(parentPath) {
        return Array.from(mindmap.children).filter((element) =>
            element.classList.contains('dashboardMindmapNode')
            && nodeParents.get(element.dataset.path) === parentPath);
    }

    function layoutMindmap() {
        const leftByDepth = new Map();
        const widestByDepth = new Map();
        for (const node of mindmapNodes) {
            node.style.position = 'absolute';
            const depth = nodeDepths.get(node.dataset.path);
            widestByDepth.set(depth, Math.max(widestByDepth.get(depth) || 0, node.offsetWidth));
        }
        let columnLeft = 0;
        for (let depth = 0; depth <= Math.max(...widestByDepth.keys()); depth += 1) {
            leftByDepth.set(depth, columnLeft);
            columnLeft += (widestByDepth.get(depth) || 0) + LEVEL_GAP;
        }
        let bottom = 0;
        for (const root of mindmapNodes.filter((node) => node.classList.contains('dashboardMindmapRoot'))) {
            bottom = layoutNode(root, bottom, leftByDepth);
        }
        let right = 0;
        for (const node of mindmapNodes) {
            right = Math.max(right, node.offsetLeft + node.offsetWidth);
        }
        mindmap.style.height = `${Math.ceil(bottom) + 8}px`;
        mindmapEdges.setAttribute('width', Math.ceil(right) + 16);
        mindmapEdges.setAttribute('height', Math.ceil(bottom) + 8);
        drawMindmapEdges();
    }

    function layoutNode(node, topY, leftByDepth) {
        const left = leftByDepth.get(nodeDepths.get(node.dataset.path));
        const children = nodeChildren.get(node.dataset.path);
        if (children.length === 0) {
            placeNode(node, left, topY + node.offsetHeight / 2);
            return topY + node.offsetHeight + SIBLING_GAP;
        }
        let cursor = topY;
        for (const child of children) {
            cursor = layoutNode(child, cursor, leftByDepth);
        }
        const centerY = (children[0]._centerY + children[children.length - 1]._centerY) / 2;
        placeNode(node, left, centerY);
        return Math.max(cursor, centerY + node.offsetHeight / 2 + SIBLING_GAP);
    }

    function placeNode(node, left, centerY) {
        node.style.left = `${left}px`;
        node.style.top = `${Math.round(centerY - node.offsetHeight / 2)}px`;
        node._centerY = centerY;
        node._left = left;
        node._right = left + node.offsetWidth;
    }

    function drawMindmapEdges() {
        for (const edge of mindmapEdges.querySelectorAll('.dashboardMindmapEdge')) {
            const parent = nodeByPath.get(edge.dataset.parent);
            const child = nodeByPath.get(edge.dataset.child);
            if (!parent || !child) {
                continue;
            }
            const bend = Math.max((child._left - parent._right) / 2, 24);
            edge.setAttribute('d',
                `M ${parent._right} ${parent._centerY} ` +
                `C ${parent._right + bend} ${parent._centerY}, ${child._left - bend} ${child._centerY}, ${child._left} ${child._centerY}`);
        }
    }

    window.addEventListener('resize', () => {
        if (mindmapLaidOut) {
            layoutMindmap();
        }
    });

    for (const node of mindmapNodes) {
        node.addEventListener('dragstart', (event) => {
            draggedGoal = node;
            event.dataTransfer.setData('text/plain', node.dataset.path);
            event.dataTransfer.effectAllowed = 'move';
        });
        node.addEventListener('dragover', (event) => {
            if (draggedGoal === null || draggedGoal === node || !node.draggable) {
                return;
            }
            if (nodeParents.get(node.dataset.path) !== nodeParents.get(draggedGoal.dataset.path)) {
                return;
            }
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
            const nodeBox = node.getBoundingClientRect();
            const dropAbove = event.clientY < nodeBox.top + nodeBox.height / 2;
            const reference = dropAbove ? node : node.nextSibling;
            if (reference === draggedGoal || reference.previousElementSibling === draggedGoal) {
                return;
            }
            const parentPath = nodeParents.get(draggedGoal.dataset.path);
            mindmap.insertBefore(draggedGoal, reference);
            nodeChildren.set(parentPath, nodesUnderParent(parentPath));
            layoutMindmap();
        });
        node.addEventListener('dragend', () => {
            if (draggedGoal !== node) {
                return;
            }
            draggedGoal = null;
            lastGoalDragAt = Date.now();
            saveDraggedGoalOrder(node);
        });
        node.addEventListener('click', () => {
            if (Date.now() - lastGoalDragAt < 400) {
                return;
            }
            openGoalDetail(node.dataset.path);
        });
    }

    function saveDraggedGoalOrder(dragged) {
        const parentPath = nodeParents.get(dragged.dataset.path);
        const loadedOrder = mindmapNodes
            .filter((node) => node.draggable && nodeParents.get(node.dataset.path) === parentPath)
            .map((node) => node.dataset.path);
        const draggedOrder = nodesUnderParent(parentPath)
            .filter((element) => element.draggable)
            .map((element) => element.dataset.path);
        if (draggedOrder.join('|') === loadedOrder.join('|')) {
            return;
        }
        const form = document.querySelector('.dashboardMindmapForm');
        form.querySelector('input[name="path"]').value = dragged.dataset.orderPath;
        form.querySelector('input[name="order"]').value = draggedOrder
            .map((path) => path.split('/').pop())
            .join(',');
        form.submit();
    }

    const selectedGoalPaths = new Set();
    const deleteForm = document.querySelector('.dashboardMindmapDeleteForm');
    const deleteButton = document.querySelector('.dashboardMindmapDelete');
    const confirmPanel = document.querySelector('.dashboardMindmapConfirm');
    const confirmSummary = document.querySelector('.dashboardMindmapConfirmSummary');
    const confirmList = document.querySelector('.dashboardMindmapConfirmList');

    function syncGoalSelection() {
        for (const node of mindmapNodes) {
            const select = node.querySelector('.dashboardMindmapSelect');
            if (select === null) {
                continue;
            }
            const selected = selectedGoalPaths.has(node.dataset.path);
            select.checked = selected;
            node.classList.toggle('dashboardMindmapSelected', selected);
        }
        const count = selectedGoalPaths.size;
        deleteButton.disabled = count === 0;
        deleteButton.textContent = count === 0 ? 'Delete selected' : `Delete selected (${count})`;
        if (count === 0) {
            deleteButton.setAttribute('title', 'Select at least one goal to delete.');
        } else {
            deleteButton.removeAttribute('title');
        }
        confirmPanel.hidden = true;
    }

    for (const select of document.querySelectorAll('.dashboardMindmapSelect')) {
        select.addEventListener('click', (event) => {
            event.stopPropagation();
            if (selectedGoalPaths.has(select.dataset.path)) {
                selectedGoalPaths.delete(select.dataset.path);
            } else {
                selectedGoalPaths.add(select.dataset.path);
            }
            syncGoalSelection();
        });
    }

    deleteButton.addEventListener('click', () => {
        if (selectedGoalPaths.size === 0) {
            return;
        }
        const count = selectedGoalPaths.size;
        confirmSummary.textContent =
            `Delete ${count} ${count === 1 ? 'goal' : 'goals'} and every file beneath`
            + ` ${count === 1 ? 'it' : 'them'}, subgoals included. A goal that also`
            + ` exists under done/ keeps its delivered record there.`;
        confirmList.textContent = '';
        for (const path of Array.from(selectedGoalPaths).sort()) {
            const item = document.createElement('li');
            item.textContent = path;
            confirmList.appendChild(item);
        }
        confirmPanel.hidden = false;
    });

    confirmPanel.querySelector('.dashboardMindmapConfirmCancel').addEventListener('click', () => {
        confirmPanel.hidden = true;
    });

    confirmPanel.querySelector('.dashboardMindmapConfirmDelete').addEventListener('click', () => {
        deleteForm.querySelector('input[name="paths"]').value =
            Array.from(selectedGoalPaths).sort().join(',');
        deleteForm.submit();
    });

    syncGoalSelection();

    const goalDetailsScript = document.getElementById('dashboardMindmapDetails');
    const goalDetails = goalDetailsScript !== null
        ? JSON.parse(goalDetailsScript.textContent)
        : {};
    const goalDetail = document.getElementById('dashboardGoalDetail');

    function openGoalDetail(path) {
        const detail = goalDetails[path];
        if (detail === undefined) {
            return;
        }
        for (const node of mindmapNodes) {
            node.classList.toggle('dashboardMindmapOpen', node.dataset.path === path);
        }
        goalDetail.querySelector('.dashboardGoalDetailPlaceholder').hidden = true;
        const body = goalDetail.querySelector('.dashboardGoalDetailBody');
        body.hidden = false;
        fillGoalBreadcrumbs(path);
        goalDetail.querySelector('.dashboardGoalDetailName').textContent = detail.name;
        const state = goalDetail.querySelector('.dashboardGoalDetailState');
        state.hidden = detail.state === 'planned';
        state.textContent = detail.state === 'done' ? 'Completed' : 'In progress';
        goalDetail.querySelector('.dashboardGoalDetailProse').textContent = detail.prose;
        const missing = goalDetail.querySelector('.dashboardGoalDetailMissing');
        const editForm = goalDetail.querySelector('.dashboardFileForm');
        const editDisclosure = editForm.querySelector('.dashboardFileEdit');
        missing.hidden = detail.descriptionPath !== null;
        editForm.hidden = detail.descriptionPath === null;
        editDisclosure.open = false;
        editForm.querySelector('input[name="path"]').value = detail.descriptionPath;
        editForm.querySelector('textarea[name="content"]').value = detail.content;
        const sessionsBlock = goalDetail.querySelector('.dashboardGoalSessions');
        const sessionsList = goalDetail.querySelector('.dashboardGoalSessionList');
        sessionsList.textContent = '';
        const sessions = detail.sessions || [];
        sessionsBlock.hidden = sessions.length === 0;
        for (const session of sessions) {
            const item = document.createElement('li');
            const link = document.createElement('a');
            link.setAttribute('href', session.url);
            link.textContent = session.title;
            const time = document.createElement('span');
            time.className = 'dashboardGoalSessionTime';
            time.textContent = session.time;
            item.appendChild(link);
            item.appendChild(time);
            sessionsList.appendChild(item);
        }
        const selectedNode = nodeByPath.get(path);
        if (selectedNode !== undefined) {
            selectedNode.scrollIntoView({ block: 'center' });
        }
    }

    function fillGoalBreadcrumbs(path) {
        const breadcrumbs = goalDetail.querySelector('.dashboardBreadcrumbs');
        breadcrumbs.textContent = '';
        const segments = path.split('/');
        for (let depth = 0; depth < segments.length; depth += 1) {
            if (depth > 0) {
                const separator = document.createElement('span');
                separator.className = 'dashboardBreadcrumbSeparator';
                separator.textContent = '›';
                breadcrumbs.appendChild(separator);
            }
            const segmentPath = segments.slice(0, depth + 1).join('/');
            const isGoalHere = segmentPath === path;
            const isKnownGoal = goalDetails[segmentPath] !== undefined;
            if (depth === 0 || isGoalHere || !isKnownGoal) {
                const label = document.createElement('span');
                label.className = 'dashboardBreadcrumb';
                label.textContent = segments[depth];
                breadcrumbs.appendChild(label);
            } else {
                const jump = document.createElement('button');
                jump.type = 'button';
                jump.className = 'dashboardBreadcrumb dashboardBreadcrumbJump';
                jump.textContent = segments[depth];
                jump.addEventListener('click', () => openGoalDetail(segmentPath));
                breadcrumbs.appendChild(jump);
            }
        }
    }

    const savedDescriptionPath = new URLSearchParams(location.search).get('saved') || '';
    if (savedDescriptionPath !== '') {
        for (const [path, detail] of Object.entries(goalDetails)) {
            if (detail.descriptionPath === savedDescriptionPath) {
                openGoalDetail(path);
                break;
            }
        }
    }

    if (sections.some((section) => section.id === 'mindmap' && section.classList.contains('active'))) {
        ensureMindmapLayout();
    }
}
