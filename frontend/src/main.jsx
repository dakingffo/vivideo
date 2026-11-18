import {createRoot} from 'react-dom/client';
import {flushSync} from 'react-dom';
import {App} from './shell';
import {startWorkspace} from './workspace';

const root = createRoot(document.getElementById('app'));
flushSync(() => root.render(<App />));
startWorkspace();
