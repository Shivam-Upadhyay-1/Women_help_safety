// Sample data only. Replace with API calls once the backend exists.

export const user = {
  name: 'Ananya Rao',
  first: 'Ananya',
  area: 'Market Rd, Ward 12',
}

export const contacts = [
  { id: 1, name: 'Priya Menon', relation: 'Friend', phone: '+91 98•••• 4120', via: ['SMS', 'Call'], sharing: true, initials: 'PM' },
  { id: 2, name: 'Lakshmi Rao', relation: 'Mother', phone: '+91 94•••• 7781', via: ['SMS', 'Call', 'Email'], sharing: true, initials: 'LR' },
  { id: 3, name: 'Kavya S.', relation: 'Roommate', phone: '+91 99•••• 0563', via: ['SMS'], sharing: false, initials: 'KS' },
  { id: 4, name: 'Ward 12 Police Helpdesk', relation: 'Local police', phone: '080 •••• 2210', via: ['Call'], sharing: false, initials: 'PH' },
]

// Map units: 1 unit ≈ 1.4 m. User sits at (360, 300).
export const places = [
  {
    id: 'park', n: 1, name: 'Lakeside Park, east gate', type: 'Open space',
    x: 250, y: 440, route: [[360, 300], [360, 440], [250, 440]],
    open: true, lit: true, staffed: true,
    tags: ['Open 24 h', 'Well lit', 'Guard on duty'],
    note: 'Large open lawn by the gate. Security guard posted until 23:00 and a help point by the lamp post.',
  },
  {
    id: 'metro', n: 2, name: 'Station Rd metro concourse', type: 'Transit hub',
    x: 360, y: 120, route: [[360, 300], [360, 120]],
    open: true, lit: true, staffed: true,
    tags: ['Open till 23:30', 'CCTV', 'Staffed'],
    note: 'Ticket counter staff and station security. Route passes the edge of the crowded stretch.',
  },
  {
    id: 'police', n: 3, name: 'Police assistance booth', type: 'Police',
    x: 560, y: 120, route: [[360, 300], [360, 120], [560, 120]],
    open: true, lit: true, staffed: true,
    tags: ['Open 24 h', 'Staffed'],
    note: 'Two officers on evening shift. Women helpdesk available.',
  },
  {
    id: 'hospital', n: 4, name: 'Ridge General Hospital', type: 'Hospital',
    x: 560, y: 440, route: [[360, 300], [360, 440], [560, 440]],
    open: true, lit: true, staffed: true,
    tags: ['Open 24 h', 'Well lit', 'Staffed'],
    note: 'Emergency entrance faces Lake View Rd.',
  },
  {
    id: 'pharmacy', n: 5, name: 'CityCare Pharmacy', type: 'Shop',
    x: 160, y: 120, route: [[360, 300], [360, 280], [160, 280], [160, 120]],
    open: true, lit: false, staffed: true,
    tags: ['Open 24 h', 'Staffed'],
    note: 'Small storefront. Street outside is poorly lit after 22:00.',
  },
]

export const activity = [
  { t: '21:42', kind: 'crowd', tone: 'warn', title: 'Crowding detected near you', detail: 'Foot traffic on Market Rd is 3.1× the usual level for this hour.' },
  { t: '21:30', kind: 'checkin', tone: 'ok', title: 'Check-in confirmed', detail: 'You confirmed you were safe. Next check-in at 22:30.' },
  { t: '21:12', kind: 'sound', tone: 'neutral', title: 'Siren heard nearby', detail: 'Ambulance siren matched with 71% confidence. No action needed.' },
  { t: '20:55', kind: 'share', tone: 'neutral', title: 'Location shared', detail: 'Priya and Lakshmi can see your live location until 23:00.' },
  { t: '20:40', kind: 'voice', tone: 'neutral', title: 'Voice check', detail: 'Stress read at 28/100 during your last call. Calm.' },
  { t: '19:05', kind: 'route', tone: 'ok', title: 'Walk completed', detail: 'Office to Station Rd metro, 1.2 km. Arrived as expected.' },
]

export const fullLog = [
  ...activity,
  { t: 'Yesterday 23:10', kind: 'checkin', tone: 'warn', title: 'Check-in missed', detail: 'No response for 5 min. Priya was notified, then you confirmed at 23:16.' },
  { t: 'Yesterday 22:48', kind: 'sound', tone: 'danger', title: 'Possible scream detected', detail: 'Matched at 64%. You dismissed it as a false alarm.' },
  { t: 'Yesterday 18:20', kind: 'route', tone: 'ok', title: 'Walk completed', detail: 'Gym to home, 900 m.' },
  { t: '2 Dec 21:02', kind: 'sos', tone: 'danger', title: 'SOS test', detail: 'You ran a test alert. 2 of 2 contacts received it.' },
]

export const chat = [
  { from: 'ai', text: 'Hi Ananya. I’m here. How are you feeling right now?' },
  { from: 'me', text: 'A bit uneasy. It’s really crowded on this road and someone keeps walking close behind me.', emotion: 'Fear', conf: 72 },
  { from: 'ai', text: 'That sounds uncomfortable, and it’s right to trust that feeling. Lakeside Park’s east gate is 4 minutes away and has a guard on duty. Would you like me to share your route with Priya while you walk?' },
  { from: 'me', text: 'Yes, please share it.', emotion: 'Neutral', conf: 64 },
  { from: 'ai', text: 'Done. Priya can now see your route and live location. I’ll stay with you until you reach the gate.' },
]

export const stressSeries = [
  22, 24, 23, 26, 25, 28, 27, 30, 29, 31, 28, 27, 29, 33, 36, 34, 38, 41, 39, 44,
  47, 45, 49, 52, 48, 46, 43, 41, 39, 37, 36, 38, 35, 34, 33, 35, 34, 32, 34, 34,
]
