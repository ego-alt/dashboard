import { render } from 'preact';
import './fonts/inter/inter.css';
import './index.css';
import App from './App.jsx';
import { AuthProvider } from './auth.jsx';

render(
  <AuthProvider>
    <App />
  </AuthProvider>,
  document.getElementById('root'),
);
