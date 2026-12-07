class HologramArrows {
    static createCurvedArrow(sourceEl, targetEl) {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.classList.add('hologram-arrow');
        svg.style.position = 'fixed';
        svg.style.pointerEvents = 'none';
        svg.style.zIndex = '1000';
        svg.style.overflow = 'visible';
        svg.style.top = '0';
        svg.style.left = '0';
        svg.style.width = '100%';
        svg.style.height = '100%';

        const sourceRect = sourceEl.getBoundingClientRect();
        const targetRect = targetEl.getBoundingClientRect();

        const x1 = sourceRect.left + sourceRect.width / 2;
        const y1 = sourceRect.top + sourceRect.height / 2;
        const x2 = targetRect.left + targetRect.width / 2;
        const y2 = targetRect.top + targetRect.height / 2;

        const dx = x2 - x1;
        const dy = y2 - y1;
        const cx1 = x1 + dx * 0.25;
        const cy1 = y1 + dy * 0.1 - Math.abs(dx) * 0.3;
        const cx2 = x1 + dx * 0.75;
        const cy2 = y1 + dy * 0.9 - Math.abs(dx) * 0.3;

        const d = `M ${x1} ${y1} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${y2}`;

        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', d);
        path.setAttribute('stroke', '#ffcc00');
        path.setAttribute('stroke-width', '3');
        path.setAttribute('fill', 'none');
        path.setAttribute('stroke-dasharray', '6,4');

        svg.appendChild(path);

        const tangentX = x2 - cx2;
        const tangentY = y2 - cy2;
        const angle = Math.atan2(tangentY, tangentX);
        const arrowSize = 20;
        const ax = x2;
        const ay = Math.max(y2 - arrowSize * 0.35 * Math.sin(angle) - 20, y2);

        const marker = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
        marker.setAttribute('points',
            `${ax},${ay} ${ax - arrowSize * Math.cos(angle - 0.4)},${ay - arrowSize * Math.sin(angle - 0.4)} ${ax - arrowSize * Math.cos(angle + 0.4)},${ay - arrowSize * Math.sin(angle + 0.4)}`
        );
        marker.setAttribute('fill', '#ffcc00');
        svg.appendChild(marker);

        return svg;
    }

    static createFocusArrow(sourceEl, targetEl) {
        const arrow = HologramArrows.createCurvedArrow(sourceEl, targetEl);
        document.body.appendChild(arrow);
        sourceEl.classList.add('hover');
        targetEl.classList.add('hover');
        return arrow;
    }

    static addHoverArrow(sourceEl, targetEl) {
        let arrow = null;
        let hideTimeout = null;

        const showArrow = () => {
            if (hideTimeout) {
                clearTimeout(hideTimeout);
                hideTimeout = null;
            }
            if (!arrow || !arrow.parentNode) {
                arrow = HologramArrows.createCurvedArrow(sourceEl, targetEl);
                document.body.appendChild(arrow);
            }
            sourceEl.classList.add('hover');
            targetEl.classList.add('hover');
        };

        const hideArrow = () => {
            if (hideTimeout) return;
            hideTimeout = setTimeout(() => {
                if (arrow && arrow.parentNode) {
                    arrow.remove();
                }
                arrow = null;
                sourceEl.classList.remove('hover');
                targetEl.classList.remove('hover');
                hideTimeout = null;
            }, 100);
        };

        sourceEl.addEventListener('mouseenter', showArrow);
        sourceEl.addEventListener('mouseleave', hideArrow);
        targetEl.addEventListener('mouseenter', showArrow);
        targetEl.addEventListener('mouseleave', hideArrow);
    }
}

window.HologramArrows = HologramArrows;
