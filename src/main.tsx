import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { loadAtelierSettings } from './utils/settingsStorage';
import './styles.css';
import './studio.css';
import './design/workspace.css';
import './design/chapter.css';
import './design/automation.css';
import './design/hyperflow.css';

const initialTheme = loadAtelierSettings().appearance?.theme;
if (initialTheme) {
  document.documentElement.dataset.theme = initialTheme;
}

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);
