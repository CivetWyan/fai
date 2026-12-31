// Software-painted Win32 window so both BitBlt and Windows Graphics Capture can see it.
// Receives pixels and a narrow, public caption feed from the local studio. No network.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

public sealed class Caption {
    public string status, surface, stage, title, action, goal, clock;
    public bool hud, live, paused;
}

internal sealed class BiliWindow : Form {
    const int Header = 4096, Slot = 1920 * 1080 * 4;
    readonly MemoryMappedViewAccessor memory;
    readonly Process parent;
    readonly Timer timer = new Timer();
    readonly Stopwatch watch = Stopwatch.StartNew();
    readonly JavaScriptSerializer decoder = new JavaScriptSerializer();
    readonly Color gold = Color.FromArgb(255, 184, 77);
    readonly Color pale = Color.FromArgb(205, 213, 222);
    readonly Color glass = Color.FromArgb(238, 13, 17, 23);
    readonly Font large = Face(74, true), title = Face(36, true), normal = Face(26, true);
    readonly Font small = Face(22, false), strong = Face(22, true), mini = Face(19, true);
    Bitmap cover;
    Caption info = new Caption {status="等待入场", hud=true};
    int lastFrame, lastInfo;
    long frameAt = -10000, infoAt, parentAt;
    bool live;
    string lastText;

    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int w, int h, uint flags);
    static Font Face(int px, bool bold) {
        return new Font("Microsoft YaHei UI", px, bold ? FontStyle.Bold : FontStyle.Regular, GraphicsUnit.Pixel);
    }

    [STAThread]
    static int Main(string[] args) {
        if (args.Length != 2 || !args[0].StartsWith("Local\\faiThink-")) return 2;
        try {
            SetThreadDpiAwarenessContext(new IntPtr(-4));
            Application.EnableVisualStyles();
            using (var parent = Process.GetProcessById(Int32.Parse(args[1])))
            using (var file = MemoryMappedFile.OpenExisting(args[0],MemoryMappedFileRights.Read))
            using (var map = file.CreateViewAccessor(0,Header+2*Slot,MemoryMappedFileAccess.Read))
            using (var form = new BiliWindow(map,parent))
                Application.Run(form);
            return 0;
        } catch (Exception e) {
            File.WriteAllText("bili/window.log",e.GetType().Name+" "+e.HResult);
            return 1;
        }
    }

    BiliWindow(MemoryMappedViewAccessor memory, Process parent) {
        this.memory=memory;
        this.parent=parent;
        Text="faiThink Live";
        FormBorderStyle=FormBorderStyle.None;
        ShowInTaskbar=true;
        AutoScaleMode=AutoScaleMode.None;
        StartPosition=FormStartPosition.Manual;
        Location=Screen.PrimaryScreen.Bounds.Location;
        ClientSize=new Size(1920,1080);
        DoubleBuffered=true;
        BackColor=Color.FromArgb(15,19,26);
        SetStyle(ControlStyles.UserPaint|ControlStyles.AllPaintingInWmPaint|ControlStyles.Opaque,true);
        try { if (File.Exists("cover.jpg")) using(var img=Image.FromFile("cover.jpg")) cover=new Bitmap(img); }
        catch (Exception) { cover=null; }
        timer.Interval=15;
        timer.Tick+=delegate { TickFrame(); };
        timer.Start();
    }

    protected override bool ShowWithoutActivation { get { return true; } }
    protected override void OnShown(EventArgs e) {
        base.OnShown(e);
        // Non-activating bottom placement keeps the operator's controls visible.
        SetWindowPos(Handle,new IntPtr(1),0,0,0,0,0x0013);
    }

    protected override void OnFormClosed(FormClosedEventArgs e) {
        timer.Stop(); timer.Dispose();
        if (cover!=null) cover.Dispose();
        foreach (Font f in new Font[]{large,title,normal,small,strong,mini}) f.Dispose();
        base.OnFormClosed(e);
    }

    void TickFrame() {
        long now=watch.ElapsedMilliseconds;
        if (memory.ReadInt32(24)!=0 || now-infoAt>15000 || (now-parentAt>1000 && parent.HasExited)) {
            Close(); return;
        }
        if (now-parentAt>1000) parentAt=now;
        int ver=memory.ReadInt32(16);
        bool changed=false;
        if (ver!=lastInfo && (ver&1)==0) {
            int len=memory.ReadInt32(20);
            if (len>0 && len<=Header-32) {
                byte[] buf=new byte[len];
                memory.ReadArray(32,buf,0,len);
                if (memory.ReadInt32(16)==ver) {
                    try {
                        string text=Encoding.UTF8.GetString(buf);
                        if(text!=lastText) {
                            info=decoder.Deserialize<Caption>(text);
                            lastText=text; changed=true;
                        }
                        lastInfo=ver; infoAt=now;
                    } catch (ArgumentException) { }
                }
            }
        }
        int n=memory.ReadInt32(0);
        if (n>0 && lastFrame!=n) {
            lastFrame=n; frameAt=now; changed=true;
        }
        bool next=info.live && now-frameAt<1800 && now-infoAt<2800;
        if (next!=live) { live=next; changed=true; }
        if (changed) Invalidate();
    }

    protected override void WndProc(ref Message m) {
        if ((m.Msg==0x317 || m.Msg==0x318) && m.WParam!=IntPtr.Zero) {
            using (Graphics g=Graphics.FromHdc(m.WParam)) Render(g);
            m.Result=new IntPtr(1); return;
        }
        if (m.Msg==0x84) { m.Result=new IntPtr(2); return; } // drag the borderless window
        if (m.Msg==0xa3) { SendToBack(); return; }
        base.WndProc(ref m);
    }

    protected override void OnPaint(PaintEventArgs e) { Render(e.Graphics); }

    static void Box(Graphics g,Color c,float x,float y,float w,float h,float radius) {
        using(var brush=new SolidBrush(c)) using(var p=new GraphicsPath()) {
            float d=radius*2;
            p.AddArc(x,y,d,d,180,90); p.AddArc(x+w-d,y,d,d,270,90);
            p.AddArc(x+w-d,y+h-d,d,d,0,90); p.AddArc(x,y+h-d,d,d,90,90);
            p.CloseFigure(); g.FillPath(brush,p);
        }
    }
    static void CaptionText(Graphics g,string value,Font font,Color color,float x,float y,float w,float h) {
        using(var brush=new SolidBrush(color)) using(var fmt=new StringFormat()) {
            fmt.FormatFlags=StringFormatFlags.NoWrap;
            fmt.LineAlignment=StringAlignment.Center;
            fmt.Trimming=StringTrimming.EllipsisCharacter;
            g.DrawString(value??"",font,brush,new RectangleF(x,y,w,h),fmt);
        }
    }
    bool Game(Graphics g) {
        int n=memory.ReadInt32(0), w=memory.ReadInt32(4), h=memory.ReadInt32(8);
        if(n<=0 || w<=0 || h<=0 || w>1920 || h>1080 || n!=memory.ReadInt32(0))return false;
        IntPtr ptr=IntPtr.Add(memory.SafeMemoryMappedViewHandle.DangerousGetHandle(), Header+(n%2)*Slot);
        using(var frame=new Bitmap(w,h,w*4,PixelFormat.Format32bppRgb,ptr)) {
            if (w==1920 && h==1080) g.DrawImageUnscaled(frame,0,0);
            else {
                g.Clear(Color.Black);
                float scale=Math.Min(1920f/w,1080f/h);
                g.InterpolationMode=InterpolationMode.Bilinear;
                g.DrawImage(frame,(1920-w*scale)/2,(1080-h*scale)/2,w*scale,h*scale);
            }
        }
        return true;
    }

    void Render(Graphics g) {
        g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
        g.SmoothingMode=SmoothingMode.AntiAlias;
        if (!live || !Game(g)) {
            g.Clear(BackColor);
            if(cover!=null)g.DrawImage(cover,new Rectangle(0,0,1920,1080));
            using(var brush=new LinearGradientBrush(new Rectangle(0,0,1920,1080),
                    Color.FromArgb(247,11,14,19),Color.FromArgb(70,12,16,22),12f))
                g.FillRectangle(brush,0,0,1920,1080);
            Box(g,gold,115,379,8,194,4);
            CaptionText(g,"T H I N K L I V E     /     0 1",strong,gold,154,364,880,49);
            CaptionText(g,"异星工厂  AI 实况",large,Color.White,144,408,1190,110);
            string note = info.live ? "等待游戏画面" : info.status;
            CaptionText(g,note,normal,pale,154,530,920,54);
            CaptionText(g,"faiThink   /   SPACE AGE",small,pale,108,948,780,60);
            return;
        }
        if(!info.hud)return;
        Box(g,glass,60,54,425,64,13);
        Box(g,info.paused?gold:Color.FromArgb(97,224,165),83,79,14,14,7);
        CaptionText(g,"ThinkLive",normal,Color.White,111,54,145,64);
        CaptionText(g,info.paused ? "暂停" : info.surface,mini,gold,259,54,94,64);
        CaptionText(g,info.clock,strong,pale,354,54,128,64);
        Box(g,glass,60,829,683,188,16);
        Box(g,gold,60,846,6,154,3);
        Box(g,gold,93,857,84,36,6);
        CaptionText(g,info.stage,strong,Color.FromArgb(26,20,14),105,855,79,40);
        CaptionText(g,info.title,normal,Color.White,194,850,502,48);
        CaptionText(g,info.action,title,Color.White,89,903,616,55);
        CaptionText(g,info.goal,small,pale,91,959,621,44);
    }
}
