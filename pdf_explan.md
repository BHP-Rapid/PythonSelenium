# Minimum and maximum come from your markers: the lowest and highest values currently in the template. If you move markers, the range updates by itself.

# i dont understand this part. explain it further

When you placed the markers by hand, each one ended up at a slightly different distance from its underline. The script measures those distances, then shows you the smallest and the largest as the minimum and maximum.

How height is measured

        #employer            ← bottom of the marker  y = 609.8
                               ↕  8.9 points
        _________________    ← underline              y = 600.9

height = marker.bottom − underline.y
The script does this for all 23 fields. These are a few of them:

Marker	Marker bottom	Underline y	Height
#nationality	534.4	532.9	1.5 ← smallest
#job_title	671.3	668.9	2.4
#first_name	673.1	668.9	4.2
#employer	609.8	600.9	8.9 ← largest
So the question shows minimum 1.5, maximum 8.9.

How left margin is measured

underline starts here  x = 178
↓
|←1.5→ #department          (marker left = 179.5)
|←─6.8─→ #date_of_birth     (marker left = 184.8)

left margin = marker.left − underline.left
The smallest is #department at 1.5, and the largest is #date_of_birth at 6.8. So the question shows minimum 1.5, maximum 6.8.

What your number does
The script ignores each marker's own distance and uses your number for every field. If you enter 3, all values sit 3 points above their underline, so every row looks the same.

"If you move markers, the range updates by itself"
The minimum and maximum aren't stored anywhere. The script measures your markers every time it runs.

For example, suppose you move #employer down in the PDF so it sits 4 points above its line instead of 8.9. The largest height would then be 4.2 (#first_name), so the next run would ask:


Height above the line (minimum 1.5, maximum 4.2):
You don't need to change any code or config. The range always matches what's currently in the template.

# how did you find underline y?

It takes two steps: read every line drawn in the PDF, then pick the one just below the marker. I'll use #employer as the example.

Step 1: Read the lines from the PDF
A PDF page has a list of drawing instructions. For the underline under "Employer / Org.", your template contains:


178 600.89 m           ← m = "move the pen to" (x=178, y=600.89)
547.28 600.89 l        ← l = "draw a line to" (x=547.28, y=600.89)
S                      ← S = "show the line"
So this line goes from (178, 600.89) to (547.28, 600.89).

read_horizontal_lines goes through every instruction and keeps a line when both are true:


start y and end y are the same (within 0.1)    → it is horizontal
end x > start x                                → it is drawn left to right
Page 2 has 12 such lines. These are the ones near the top:

Line	left	right	y
under Job Title	178	547.28	668.89
under Department	178	547.28	634.89
under Employer	178	547.28	600.89
under Work Email	178	547.28	566.89
Step 2: Choose the line for the marker
The #employer marker's rectangle is:


left = 181.8   right = 231.2   bottom = 609.8   top = 621.8
find_underlines first keeps the lines that are below the marker and horizontally overlap it:


line.y < marker.top          → the line is lower than the marker's top
line.left < marker.right     → they overlap left to right
line.right > marker.left
Line y	Below 621.8?	Overlaps?	Kept?
668.89	❌ above	✅	no
634.89	❌ above	✅	no
600.89	✅	✅	yes
566.89	✅	✅	yes
68.89 (Date row)	✅	✅	yes
Several lines are still left, because every line lower on the page is also "below". So it picks the highest of them, which is the one closest to the marker:


underline = the kept line with the largest y = 600.89
Result

underline.y = 600.89
height      = marker.bottom − underline.y = 609.8 − 600.89 = 8.9
When you enter, for example, 3, the value is drawn at:


y = 600.89 + 3 = 603.89
Why the overlap check matters: the boxes around Skills and Notes are also made of lines, starting at x = 52. The overlap check makes sure a field marker never picks a line that belongs to a different part of the page.