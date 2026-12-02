import { createRoot } from 'react-dom/client'
import '../src/App.css'
import MonthlyActivity from '../src/MonthlyActivity'

const report = JSON.parse(document.getElementById('report').textContent)
createRoot(document.getElementById('root')).render(<MonthlyActivity initialReport={report} />)
