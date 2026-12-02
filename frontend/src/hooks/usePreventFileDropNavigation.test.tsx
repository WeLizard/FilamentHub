import { fireEvent, render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { usePreventFileDropNavigation } from './usePreventFileDropNavigation';

function Page() {
  usePreventFileDropNavigation();
  return (
    <main>
      <p>catalog</p>
      <div data-testid="drop-area" onDragOver={(event) => event.preventDefault()} />
      <input data-testid="file-field" type="file" />
    </main>
  );
}

function fileDrop(type: string, types: string[] = ['Files']) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'dataTransfer', { value: { types, dropEffect: 'copy' } });
  return event as Event & { dataTransfer: { dropEffect: string } };
}

describe('usePreventFileDropNavigation', () => {
  it('refuses a file dropped outside a drop area so the page is not replaced by the file', () => {
    const { getByText } = render(<Page />);
    const dragOver = fileDrop('dragover');
    const drop = fileDrop('drop');

    fireEvent(getByText('catalog'), dragOver);
    fireEvent(getByText('catalog'), drop);

    expect(dragOver.defaultPrevented).toBe(true);
    expect(dragOver.dataTransfer.dropEffect).toBe('none');
    expect(drop.defaultPrevented).toBe(true);
  });

  it('leaves drop areas, native file fields and dragged text alone', () => {
    const { getByTestId, getByText } = render(<Page />);

    const overArea = fileDrop('dragover');
    fireEvent(getByTestId('drop-area'), overArea);
    expect(overArea.dataTransfer.dropEffect).toBe('copy');

    const intoField = fileDrop('drop');
    fireEvent(getByTestId('file-field'), intoField);
    expect(intoField.defaultPrevented).toBe(false);

    const text = fileDrop('drop', ['text/plain']);
    fireEvent(getByText('catalog'), text);
    expect(text.defaultPrevented).toBe(false);
  });
});
