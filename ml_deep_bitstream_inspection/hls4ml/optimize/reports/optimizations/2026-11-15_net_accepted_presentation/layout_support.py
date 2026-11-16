"""Established report layout, extracted without archived environment setup."""
import matplotlib.pyplot as plt
from reportlab.lib import colors
from reportlab.platypus import Paragraph, Spacer, Image, Table, TableStyle, PageBreak


class Report:
    def text(self, value, style='BodyText'):
        self.story.append(Paragraph(value, self.styles[style]))
        self.story.append(Spacer(1, 7))

    def table(self, rows, widths=None):
        cells = [[Paragraph(str(cell), self.styles['CaptionSmall']) for cell in row] for row in rows]
        table = Table(cells, colWidths=widths, repeatRows=1, hAlign='LEFT')
        table.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#EAF0F6')),
                                   ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('LINEBELOW', (0, 0), (-1, 0), 0.6, colors.grey),
                                   ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
        self.story.append(table)
        self.story.append(Spacer(1, 10))

    def figure(self, name, fig, title, caption, page=True):
        # Title belongs to the image so exports remain usable without the PDF.
        fig.suptitle(title, fontsize=14, fontweight='bold', y=0.995)
        fig.tight_layout(rect=(0, 0.02, 1, 0.93))
        for extension in ['png', 'svg', 'pdf']:
            fig.savefig(self.figures / f'{name}.{extension}', dpi=180, bbox_inches='tight')
        if page:
            self.story.append(PageBreak())
        self.text(title, 'Heading1')
        width, height = fig.get_size_inches()
        scale = min(495 / width, 480 / height)
        self.story.append(Image(str(self.figures / f'{name}.png'), width=width * scale, height=height * scale))
        self.story.append(Spacer(1, 10))
        self.text(caption, 'CaptionSmall')
        self.catalog.append(dict(id=name, title=title, caption=caption))
        plt.close(fig)
