import { StrictMode, useRef, useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createPortal } from 'react-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ModalOverlay } from './ModalOverlay';
import { useModalPortalRef } from '../hooks/useModalPortalRef';

function pageRoot(): HTMLDivElement {
  const root = document.createElement('div');
  root.id = 'root';
  document.body.appendChild(root);
  return root;
}

describe('ModalOverlay focus lifecycle', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.style.overflow = '';
  });

  it('preserves React autoFocus and supports an explicit initial focus target', () => {
    const root = pageRoot();
    const { unmount } = render(
      <ModalOverlay onClose={vi.fn()}>
        <input aria-label="automatic" autoFocus />
        <button type="button">Later</button>
      </ModalOverlay>,
      { container: root },
    );
    expect(screen.getByLabelText('automatic')).toHaveFocus();
    unmount();
    const explicitRoot = pageRoot();

    function ExplicitFocus() {
      const preferred = useRef<HTMLButtonElement>(null);
      return (
        <ModalOverlay onClose={vi.fn()} initialFocusRef={preferred}>
          <button type="button">First</button>
          <button ref={preferred} type="button">Preferred</button>
        </ModalOverlay>
      );
    }
    render(<ExplicitFocus />, { container: explicitRoot });
    expect(screen.getByRole('button', { name: 'Preferred' })).toHaveFocus();
  });

  it('wraps Tab in both directions and recomputes available controls', () => {
    const root = pageRoot();
    const { rerender } = render(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">First</button>
        <button type="button">Last</button>
      </ModalOverlay>,
      { container: root },
    );
    const first = screen.getByRole('button', { name: 'First' });
    const last = screen.getByRole('button', { name: 'Last' });
    expect(first).toHaveFocus();

    last.focus();
    fireEvent.keyDown(last, { key: 'Tab' });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true });
    expect(last).toHaveFocus();

    rerender(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">First</button>
        <button type="button" disabled>Last</button>
      </ModalOverlay>,
    );
    fireEvent.keyDown(first, { key: 'Tab' });
    expect(first).toHaveFocus();
  });

  it('keeps controls from React-owned body portals in the active focus cycle', () => {
    const root = pageRoot();
    function PortaledControl() {
      const portalRef = useModalPortalRef<HTMLDivElement>();
      return createPortal(
        <div ref={portalRef} data-modal-portal="" data-testid="owned-portal">
          <button type="button">Portal action</button>
        </div>,
        document.body,
      );
    }
    render(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">Inside action</button>
        <PortaledControl />
      </ModalOverlay>,
      { container: root },
    );
    const inside = screen.getByRole('button', { name: 'Inside action' });
    const portaled = screen.getByRole('button', { name: 'Portal action' });
    expect(inside).toHaveFocus();
    portaled.focus();
    expect(portaled).toHaveFocus();
    fireEvent.keyDown(portaled, { key: 'Tab' });
    expect(inside).toHaveFocus();
    fireEvent.keyDown(inside, { key: 'Tab', shiftKey: true });
    expect(portaled).toHaveFocus();
  });

  it('restores the prior isolation state of an explicitly owned portal root', () => {
    const root = pageRoot();
    let portalRoot: HTMLDivElement | null = null;
    function ExistingPortal() {
      const registeredRef = useModalPortalRef<HTMLDivElement>();
      return createPortal(
        <div
          ref={(element) => {
            if (element) {
              element.setAttribute('inert', 'existing');
              portalRoot = element;
            }
            registeredRef(element);
          }}
          data-modal-portal=""
          aria-hidden="false"
        >
          <button type="button">Portal action</button>
        </div>,
        document.body,
      );
    }
    const { unmount } = render(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">Inside action</button>
        <ExistingPortal />
      </ModalOverlay>,
      { container: root },
    );
    expect(portalRoot).not.toBeNull();
    expect(portalRoot!).not.toHaveAttribute('aria-hidden');
    expect(portalRoot!).not.toHaveAttribute('inert');
    const detachedPortalRoot = portalRoot!;
    unmount();
    expect(detachedPortalRoot).toHaveAttribute('aria-hidden', 'false');
    expect(detachedPortalRoot).toHaveAttribute('inert', 'existing');
  });

  it('isolates a marked portal that is not registered by the modal subtree', async () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()}><button type="button">Modal action</button></ModalOverlay>,
      { container: root },
    );
    const otherRoot = document.createElement('div');
    document.body.appendChild(otherRoot);
    function UnownedPortal() {
      const portalRef = useModalPortalRef<HTMLDivElement>();
      return createPortal(
        <div ref={portalRef} data-modal-portal="" data-testid="unowned-portal">
          <button type="button">Unowned action</button>
        </div>,
        document.body,
      );
    }
    render(<UnownedPortal />, { container: otherRoot });
    const unowned = screen.getByTestId('unowned-portal');
    await waitFor(() => {
      expect(unowned).toHaveAttribute('aria-hidden', 'true');
      expect(unowned).toHaveAttribute('inert');
    });
  });

  it('keeps focus on its scope when no controls are focusable', () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()}><p>Nothing interactive</p></ModalOverlay>,
      { container: root },
    );
    const scope = screen.getByText('Nothing interactive').parentElement as HTMLElement;
    expect(scope).toHaveFocus();
    fireEvent.keyDown(scope, { key: 'Tab' });
    expect(scope).toHaveFocus();
  });

  it('skips inaccessible controls and treats a radio group as one Tab stop', () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">First</button>
        <button type="button" tabIndex={2}>Positive two</button>
        <button type="button" tabIndex={1}>Positive one</button>
        <div style={{ display: 'none' }}><button type="button">Hidden ancestor</button></div>
        <button type="button" tabIndex={-2}>Negative tab index</button>
        <details><button type="button">Closed details</button></details>
        <input type="radio" name="choice" aria-label="Unchecked radio" />
        <input type="radio" name="choice" aria-label="Checked radio" defaultChecked />
      </ModalOverlay>,
      { container: root },
    );
    const first = screen.getByRole('button', { name: 'First' });
    const positiveOne = screen.getByRole('button', { name: 'Positive one' });
    const checked = screen.getByRole('radio', { name: 'Checked radio' });
    checked.focus();
    fireEvent.keyDown(checked, { key: 'Tab' });
    expect(positiveOne).toHaveFocus();
    positiveOne.focus();
    fireEvent.keyDown(positiveOne, { key: 'Tab', shiftKey: true });
    expect(checked).toHaveFocus();
    expect(first).not.toHaveFocus();
  });

  it('contains programmatic focus and restores the opener on unmount', () => {
    const root = pageRoot();
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>Open</button>
          <button type="button">Background</button>
          {open && (
            <ModalOverlay onClose={() => setOpen(false)}>
              <button type="button" onClick={() => setOpen(false)}>Close</button>
            </ModalOverlay>
          )}
        </>
      );
    }
    render(<Harness />, { container: root });
    const opener = screen.getByRole('button', { name: 'Open' });
    opener.focus();
    fireEvent.click(opener);
    const close = screen.getByRole('button', { name: 'Close' });
    expect(close).toHaveFocus();
    screen.getByText('Background').focus();
    expect(close).toHaveFocus();
    fireEvent.click(close);
    expect(opener).toHaveFocus();
  });

  it('does not attempt to restore focus to an opener removed with the modal', () => {
    const root = pageRoot();
    function Harness() {
      const [visible, setVisible] = useState(true);
      const [open, setOpen] = useState(false);
      return visible ? (
        <>
          <button type="button" onClick={() => setOpen(true)}>Open</button>
          {open && (
            <ModalOverlay onClose={() => setVisible(false)}>
              <button type="button" onClick={() => setVisible(false)}>Remove all</button>
            </ModalOverlay>
          )}
        </>
      ) : <p>Gone</p>;
    }
    render(<Harness />, { container: root });
    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    fireEvent.click(screen.getByRole('button', { name: 'Remove all' }));
    expect(screen.getByText('Gone')).toBeInTheDocument();
    expect(document.activeElement).toBe(document.body);
  });

  it('makes only the top layer active and restores its parent and page focus', () => {
    const root = pageRoot();
    const outerClose = vi.fn();
    function NestedHarness() {
      const [outer, setOuter] = useState(false);
      const [inner, setInner] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOuter(true)}>Open outer</button>
          {outer && (
            <ModalOverlay onClose={() => { outerClose(); setOuter(false); }}>
              <button type="button" onClick={() => setInner(true)}>Open inner</button>
              {inner && (
                <ModalOverlay onClose={() => setInner(false)}>
                  <button type="button">Inner action</button>
                </ModalOverlay>
              )}
            </ModalOverlay>
          )}
        </>
      );
    }
    render(<NestedHarness />, { container: root });
    const pageOpener = screen.getByRole('button', { name: 'Open outer' });
    pageOpener.focus();
    fireEvent.click(pageOpener);
    const parentOpener = screen.getByRole('button', { name: 'Open inner' });
    fireEvent.click(parentOpener);

    const overlays = document.querySelectorAll<HTMLElement>('[data-modal-overlay]');
    expect(overlays).toHaveLength(2);
    expect(overlays[0]).toHaveAttribute('inert');
    expect(overlays[0]).toHaveAttribute('aria-hidden', 'true');
    expect(overlays[1]).not.toHaveAttribute('inert');
    expect(screen.getByRole('button', { name: 'Inner action' })).toHaveFocus();

    fireEvent.pointerDown(overlays[0], { pointerId: 1 });
    fireEvent.pointerUp(overlays[0], { pointerId: 1 });
    expect(outerClose).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Inner action' })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('button', { name: 'Inner action' })).not.toBeInTheDocument();
    expect(parentOpener).toHaveFocus();
    expect(overlays[0]).not.toHaveAttribute('inert');

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('button', { name: 'Open inner' })).not.toBeInTheDocument();
    expect(pageOpener).toHaveFocus();
  });

  it('does not let Escape fall through a nonclosable top layer', () => {
    const root = pageRoot();
    const outerClose = vi.fn();
    const innerClose = vi.fn();
    render(
      <ModalOverlay onClose={outerClose}>
        <button type="button">Outer</button>
        <ModalOverlay onClose={innerClose} closeOnEscape={false}>
          <button type="button">Inner</button>
        </ModalOverlay>
      </ModalOverlay>,
      { container: root },
    );
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(innerClose).not.toHaveBeenCalled();
    expect(outerClose).not.toHaveBeenCalled();
  });

  it('keeps the page isolated and classifies persistent body roots when resuming', () => {
    const root = pageRoot();
    const { rerender, unmount } = render(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">Modal action</button>
      </ModalOverlay>,
      { container: root },
    );
    const action = screen.getByRole('button', { name: 'Modal action' });
    expect(action).toHaveFocus();
    expect(root).toHaveAttribute('inert');
    expect(root).toHaveAttribute('aria-hidden', 'true');

    rerender(
      <ModalOverlay onClose={vi.fn()} suspended>
        <button type="button">Modal action</button>
      </ModalOverlay>,
    );
    const external = document.createElement('button');
    external.textContent = 'External dialog';
    document.body.appendChild(external);
    expect(external).not.toHaveAttribute('inert');
    external.focus();
    expect(external).toHaveFocus();
    rerender(
      <ModalOverlay onClose={vi.fn()}>
        <button type="button">Modal action</button>
      </ModalOverlay>,
    );
    expect(action).toHaveFocus();
    expect(external).toHaveAttribute('inert');
    expect(external).toHaveAttribute('aria-hidden', 'true');
    unmount();
    expect(external).not.toHaveAttribute('inert');
    expect(external).not.toHaveAttribute('aria-hidden');
  });

  it('restores existing root attributes and body overflow after nested StrictMode cleanup', () => {
    const root = pageRoot();
    root.setAttribute('aria-hidden', 'false');
    root.setAttribute('inert', 'existing');
    document.body.style.overflow = 'clip';
    const { unmount } = render(
      <StrictMode>
        <ModalOverlay onClose={vi.fn()}>
          <ModalOverlay onClose={vi.fn()}><button type="button">Top</button></ModalOverlay>
        </ModalOverlay>
      </StrictMode>,
      { container: root },
    );
    expect(document.body.style.overflow).toBe('hidden');
    unmount();
    expect(document.body.style.overflow).toBe('clip');
    expect(root).toHaveAttribute('aria-hidden', 'false');
    expect(root).toHaveAttribute('inert', 'existing');
  });

  it('isolates unrelated body roots and restores their existing accessibility state', () => {
    const root = pageRoot();
    const widget = document.createElement('aside');
    widget.setAttribute('aria-hidden', 'false');
    widget.setAttribute('inert', 'existing');
    document.body.appendChild(widget);
    const { unmount } = render(
      <ModalOverlay onClose={vi.fn()}><button type="button">Action</button></ModalOverlay>,
      { container: root },
    );
    expect(widget).toHaveAttribute('aria-hidden', 'true');
    expect(widget).toHaveAttribute('inert');
    const toast = document.createElement('div');
    document.body.appendChild(toast);
    return Promise.resolve().then(() => {
      expect(toast).toHaveAttribute('aria-hidden', 'true');
      expect(toast).toHaveAttribute('inert');
      unmount();
      expect(widget).toHaveAttribute('aria-hidden', 'false');
      expect(widget).toHaveAttribute('inert', 'existing');
      expect(toast).not.toHaveAttribute('aria-hidden');
      expect(toast).not.toHaveAttribute('inert');
    });
  });

  it('closes only after a same-pointer press and release on the top backdrop', () => {
    const root = pageRoot();
    const onClose = vi.fn();
    render(
      <ModalOverlay onClose={onClose}>
        <button type="button">Content</button>
      </ModalOverlay>,
      { container: root },
    );
    const content = screen.getByRole('button', { name: 'Content' });
    const backdrop = content.parentElement as HTMLElement;
    fireEvent.pointerDown(content, { pointerId: 1 });
    fireEvent.pointerUp(backdrop, { pointerId: 1 });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(backdrop, { pointerId: 2 });
    fireEvent.pointerUp(content, { pointerId: 2 });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(backdrop, { pointerId: 3 });
    fireEvent.pointerCancel(backdrop, { pointerId: 3 });
    fireEvent.pointerUp(backdrop, { pointerId: 3 });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(backdrop, { pointerId: 4, pointerType: 'touch' });
    fireEvent.pointerUp(backdrop, { pointerId: 5, pointerType: 'touch' });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(backdrop, { pointerId: 6, pointerType: 'touch' });
    fireEvent.pointerUp(backdrop, { pointerId: 6, pointerType: 'touch' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('declares a modal dialog region only while the background is actually inert', () => {
    const root = pageRoot();
    const { rerender } = render(
      <ModalOverlay onClose={vi.fn()} dialogLabel="Assign slot">
        <button type="button">Inside</button>
      </ModalOverlay>,
      { container: root },
    );
    const dialog = screen.getByRole('dialog', { name: 'Assign slot' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    rerender(
      <ModalOverlay onClose={vi.fn()} dialogLabel="Assign slot" suspended>
        <button type="button">Inside</button>
      </ModalOverlay>,
    );
    expect(dialog).not.toHaveAttribute('aria-modal');
    const overlay = dialog.closest('[data-modal-overlay]') as HTMLElement | null;
    expect(overlay).toHaveAttribute('aria-hidden', 'true');
  });

  it('names the dialog region from a visible heading id', () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()} dialogLabelledBy="slot-title">
        <h2 id="slot-title">Gate 3</h2>
      </ModalOverlay>,
      { container: root },
    );
    expect(screen.getByRole('dialog')).toHaveAccessibleName('Gate 3');
  });

  it('leaves the dialog region to a panel that already declares one', () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()} dialogLabel="Ignored">
        <section role="dialog" aria-modal="true" aria-label="Panel">
          Inside
        </section>
      </ModalOverlay>,
      { container: root },
    );
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    expect(screen.getByRole('dialog')).toHaveAccessibleName('Panel');
  });

  it('names a silent panel from its first visible heading', () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()}>
        <h3>Новый пресет</h3>
        <button type="button">Save</button>
      </ModalOverlay>,
      { container: root },
    );
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAccessibleName('Новый пресет');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
  });

  it('renames the region when the heading arrives with loaded data', () => {
    const root = pageRoot();
    const { rerender } = render(
      <ModalOverlay onClose={vi.fn()}><button type="button">Save</button></ModalOverlay>,
      { container: root },
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    rerender(
      <ModalOverlay onClose={vi.fn()}>
        <h2>Прайс-лист</h2>
        <button type="button">Save</button>
      </ModalOverlay>,
    );
    expect(screen.getByRole('dialog')).toHaveAccessibleName('Прайс-лист');
  });

  it('does not declare a dialog region it cannot name', () => {
    const root = pageRoot();
    render(
      <ModalOverlay onClose={vi.fn()}>
        <p>Nothing titled</p>
        <button type="button">Action</button>
      </ModalOverlay>,
      { container: root },
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const scope = screen.getByText('Nothing titled').parentElement as HTMLElement;
    expect(scope).not.toHaveAttribute('aria-modal');
    expect(scope).not.toHaveAttribute('role');
  });
});
