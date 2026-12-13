from pathlib import Path
s=Path('brief.md').read_text();assert all('## '+h in s for h in ['Problem','Approach','Risks']);assert 100<=len(s.split())<=180;print('brief smoke PASS')
