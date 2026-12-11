using System;
using System.Drawing;
using System.Windows.Forms;

namespace DormElectricity {
    internal sealed class NoticeWindow : Form {
        public event Action<bool> Answered;

        public NoticeWindow(string title, string caption, string message, bool decision) {
            Text = title;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = false;
            MaximizeBox = false;
            ClientSize = new Size(500, 270);
            MinimumSize = new Size(400, 245);
            AutoScaleMode = AutoScaleMode.Dpi;

            var layout = new TableLayoutPanel {
                Dock = DockStyle.Fill, Padding = new Padding(14),
                ColumnCount = 1, RowCount = 3
            };
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            Controls.Add(layout);
            layout.Controls.Add(new Label {
                Text = caption, Dock = DockStyle.Fill, AutoSize = true,
                Padding = new Padding(0, 0, 0, 8), UseMnemonic = false
            }, 0, 0);
            layout.Controls.Add(new TextBox {
                Text = message, Dock = DockStyle.Fill, Multiline = true, ReadOnly = true,
                ScrollBars = ScrollBars.Vertical, BackColor = SystemColors.Window,
                TabStop = false
            }, 0, 1);
            var buttons = new FlowLayoutPanel {
                AutoSize = true, FlowDirection = FlowDirection.RightToLeft, Dock = DockStyle.Fill,
                Padding = new Padding(0, 7, 0, 0), WrapContents = false
            };
            layout.Controls.Add(buttons, 0, 2);
            var dismiss = new Button { Text = decision ? "否，停止查询" : "确定", AutoSize = true };
            dismiss.Click += delegate { Submit(false); };
            buttons.Controls.Add(dismiss);
            AcceptButton = dismiss;
            CancelButton = dismiss;
            if (decision) {
                var allow = new Button { Text = "是，继续查询", AutoSize = true };
                allow.Click += delegate { Submit(true); };
                buttons.Controls.Add(allow);
            }
            Shown += delegate { dismiss.Focus(); };
        }

        private void Submit(bool answer) {
            if (Answered != null) Answered(answer);
        }
    }
}
