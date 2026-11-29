"""Trei figuri compacte, calculate exclusiv din tabelele și partițiile salvate."""
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, ft2font
import hashlib
import importlib.metadata
from pathlib import Path

from cp3.experiment import key
from .protocol import FIGURES


def render_signature():
    """Bibliotecile efectiv încărcate și fontul rezolvat, nu versiunile sistemului."""
    font=Path(font_manager.findfont(font_manager.FontProperties()))
    return dict(matplotlib=matplotlib.__version__,freetype=ft2font.__freetype_version__,
                freetype_build=ft2font.__freetype_build_type__,pillow=importlib.metadata.version("Pillow"),
                backend=matplotlib.get_backend().lower(),font_sha256=hashlib.sha256(font.read_bytes()).hexdigest(),
                font_family=list(matplotlib.rcParams["font.family"]),
                text_hinting=matplotlib.rcParams["text.hinting"],
                text_antialiased=matplotlib.rcParams["text.antialiased"])


def require_render_environment():
    from cp4.delivery import reference
    from cp3.io import require
    expected=reference()["render_environment"]
    actual=render_signature()
    require(actual==expected,"Mediu de randare incompatibil cu PNG-urile validate. "
            "Folosește environment_CP4_win64.txt conform README. "
            f"Diferențe: { {n:dict(expected=expected[n],actual=actual.get(n)) for n in expected if actual.get(n)!=expected[n]} }")


def generate(inputs,models,tables,root):
    require_render_environment()
    plt.rcParams.update({"font.size":10,"axes.titlesize":11,"figure.facecolor":"white"})
    mask=inputs["arrays"]["splits"]=="test"
    main=tables["tabel_principal.csv"].set_index("case")
    fig,axes=plt.subplots(2,2,figsize=(14,10))
    for i,w in enumerate(["1zi","7zile"]):
        for j,method in enumerate(["PCA","UMAP"]):
            identifier=key(w,"TOATE",method,11 if method=="UMAP" else None)
            xy=inputs["arrays"][identifier][mask]
            labels=models[identifier]["labels"][mask]
            flag=models[identifier]["decision"][mask]<0
            r=main.loc[identifier]
            ax=axes[i,j]
            ax.scatter(xy[:,0],xy[:,1],c=labels,cmap="tab10",vmin=0,vmax=9,s=20,alpha=.8)
            ax.scatter(xy[flag,0],xy[flag,1],facecolors="none",edgecolors="black",s=65,lw=1)
            ax.set_title(f"ERA5 + MODIS + NOAA | {w} | {method}"+(" seed 11" if method=="UMAP" else "")+
                         f"\nk={int(r.selected_k)}; S={r.test_silhouette:.3f}; anomalii={int(flag.sum())}/343"+
                         f"\nARI bootstrap: {r.bootstrap_ari_mean:.3f} [{r.bootstrap_ari_p025:.3f}, {r.bootstrap_ari_p975:.3f}]")
            ax.set_xlabel(method+" 1")
            ax.set_ylabel(method+" 2")
    fig.suptitle("CP4 | Grupări și anomalii pe aceleași 343 de zile de test",fontsize=16)
    fig.text(.5,.017,"Cercuri negre: Isolation Forest, prag train 5%. Culorile sunt ID-uri locale; axele nu se compară între panouri.\n"
             "Intervale descriptive bootstrap 14 zile × 30; proiecții fixe. Grupările nu reprezintă clase de risc de incendiu.",ha="center",fontsize=10)
    fig.tight_layout(rect=(0,.07,1,.94))
    fig.savefig(root/FIGURES[0],dpi=170)
    plt.close(fig)

    fig,axes=plt.subplots(2,3,figsize=(16,10),gridspec_kw={"width_ratios":[1,1,1.1]})
    for i,method in enumerate(["PCA","UMAP"]):
        ids=[key("1zi",g,method,11 if method=="UMAP" else None) for g in ["ERA5","TOATE"]]
        for j,identifier in enumerate(ids):
            xy=inputs["arrays"][identifier][mask]
            labels=models[identifier]["labels"][mask]
            axes[i,j].scatter(xy[:,0],xy[:,1],c=labels,cmap="tab10",vmin=0,vmax=9,s=18,alpha=.75)
            r=main.loc[identifier]
            axes[i,j].set_title(f"{['ERA5','ERA5 + MODIS + NOAA'][j]} | {method}, 1 zi\nk={int(r.selected_k)}; S={r.test_silhouette:.3f}")
            axes[i,j].set_xlabel(method+" 1")
            axes[i,j].set_ylabel(method+" 2")
        cross=tables["intersectii_clustere.csv"]
        part=cross[cross.case.eq(ids[1])&cross.other.eq(ids[0])&cross.split.eq("test")]
        matrix=part.pivot(index="toate_cluster",columns="other_cluster",values="within_toate_pct")
        counts=part.pivot(index="toate_cluster",columns="other_cluster",values="n")
        ax=axes[i,2]
        im=ax.imshow(matrix,vmin=0,vmax=100,cmap="Blues",aspect="auto")
        for r in range(len(matrix)):
            for c in range(len(matrix.columns)):
                ax.text(c,r,f"{matrix.iloc[r,c]:.1f}%\n(n={counts.iloc[r,c]})",ha="center",va="center",color="white" if matrix.iloc[r,c]>60 else "black")
        ax.set_xticks(range(len(matrix.columns)),matrix.columns)
        ax.set_yticks(range(len(matrix)),matrix.index)
        ax.set_xlabel("Cluster ERA5")
        ax.set_ylabel("Cluster TOATE")
        comparison=tables["ablatii.csv"]
        ari=comparison.loc[comparison.left.eq(ids[1])&comparison.right.eq(ids[0]),"ari_test"].iloc[0]
        ax.set_title(f"Aceleași zile: intersecții ale grupărilor\nARI ERA5–TOATE={ari:.3f}")
        fig.colorbar(im,ax=ax,label="% în fiecare cluster TOATE",shrink=.7)
    fig.suptitle("O sursă versus fuziunea surselor | comparație declarată: 1 zi, PCA și UMAP seed 11",fontsize=14)
    fig.text(.5,.018,"Partițiile diferă; diferența singură nu demonstrează o structură nouă stabilă.\n"
             "Profilurile, anotimpurile, bootstrap-ul, toate seed-urile și controlul la același k sunt raportate în CSV.\n"
             "Diferențele din aceste panouri nu demonstrează singure o structură suplimentară datorată fuziunii.",ha="center",fontsize=10)
    fig.tight_layout(rect=(0,.09,1,.95))
    fig.savefig(root/FIGURES[1],dpi=170)
    plt.close(fig)

    fig,axes=plt.subplots(2,2,figsize=(14,10),sharex=True)
    boot=tables["bootstrap_detaliat.csv"]
    seed=tables["seeduri_detaliat.csv"]
    groups=["ERA5","MODIS","NOAA","ERA5_MODIS","ERA5_NOAA","MODIS_NOAA","TOATE"]
    names=["ERA5","MODIS","NOAA","E+M","E+N","M+N","TOATE"]
    for i,w in enumerate(["1zi","7zile"]):
        for j,method in enumerate(["PCA","UMAP"]):
            ax=axes[i,j]
            data=[]
            for g in groups:
                identifier=key(w,g,method,11 if method=="UMAP" else None)
                k=int(main.loc[identifier,"selected_k"])
                data.append(boot.loc[boot.case.eq(identifier)&boot.k.eq(k),"ari_reference"].to_numpy())
            ax.boxplot(data,positions=np.arange(len(groups)),widths=.5,showfliers=True)
            if method=="UMAP":
                for pos,g in enumerate(groups):
                    part=seed[seed.window.eq(w)&seed.group.eq(g)&seed.kind.eq("pair")]
                    values=part.ari_between_seeds.to_numpy()
                    ax.errorbar(pos+.25,values.mean(),yerr=[[values.mean()-values.min()],[values.max()-values.mean()]],
                                fmt="o",color="darkorange",capsize=3,ms=5)
            ax.set_title(f"{w} | {method} | k ales pe validation")
            ax.set_xticks(range(len(groups)),names)
            ax.set_ylim(-.1,1.07)
            ax.set_ylabel("ARI pe test")
            ax.grid(axis="y",alpha=.2)
    fig.suptitle("Stabilitatea clustering-ului versus stabilitatea reprezentării",fontsize=16)
    fig.text(.5,.018,"Boxplot: 30 bootstrap-uri train, proiecție fixă; mediană, Q1–Q3, mustăți 1,5×IQR, toate punctele extreme.\n"
             "Portocaliu: media și intervalul observat pentru 10 perechi dintre 5 seed-uri UMAP; perechile nu sunt independente.",ha="center",fontsize=10)
    fig.tight_layout(rect=(0,.07,1,.95))
    fig.savefig(root/FIGURES[2],dpi=170)
    plt.close(fig)
