import '@testing-library/jest-dom/vitest';
import { configure } from '@testing-library/react';

// A full run keeps both workers busy for minutes, and heavy forms then take
// longer than the library's one-second wait to appear while passing alone.
configure({ asyncUtilTimeout: 3000 });
