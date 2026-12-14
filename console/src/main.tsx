import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { boot } from './lib/app';
import './styles.css';

void boot().then((ctx) => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App ctx={ctx} />
    </StrictMode>,
  );
});
